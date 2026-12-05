/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#define _FILE_OFFSET_BITS 64
#include <SDL.h>
#include <mpg123.h>
#include <ft2build.h>
#include FT_FREETYPE_H
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { W=640, H=480, FFT=1024, BANDS=56, DEPTH=24, RING=32768 };
struct player {
    mpg123_handle *decoder;
    SDL_AudioDeviceID audio;
    long rate;
    int channels;
    int64_t duration, cursor;
    float gain, samples[RING], window[FFT], trail[DEPTH][BANDS];
    unsigned row;
    int paused, ended;
};
struct label { SDL_Texture *texture; int w,h; };
struct view {
    SDL_Renderer *r;
    FT_Library ft;
    FT_Face face;
    struct label title, artist, buttons[4], time, mode;
    int second, paused, focus;
};

static void color(SDL_Renderer *r,int red,int green,int blue) {
    SDL_SetRenderDrawColor(r,red,green,blue,255);
}
static struct label text(struct view *v,const char *s,int size,int max_width) {
    struct label out={0};
    Uint32 *chars=(Uint32 *)SDL_iconv_string("UTF-32LE","UTF-8",s,strlen(s)+1);
    if (!chars || FT_Set_Pixel_Sizes(v->face,0,size)) { SDL_free(chars); return out; }
    SDL_Surface *surface=SDL_CreateRGBSurfaceWithFormat(0,max_width,size+10,32,SDL_PIXELFORMAT_ARGB8888);
    if (!surface) { SDL_free(chars); return out; }
    SDL_FillRect(surface,NULL,0);
    int x=1;
    for (const Uint32 *p=chars; *p && x<max_width; ++p) {
        if (FT_Load_Char(v->face,*p,FT_LOAD_RENDER)) continue;
        FT_GlyphSlot g=v->face->glyph;
        for (unsigned y=0; y<g->bitmap.rows; y++) {
            int yy=size-g->bitmap_top+(int)y;
            if (yy<0 || yy>=surface->h) continue;
            Uint32 *row=(Uint32 *)((char *)surface->pixels+yy*surface->pitch);
            for (unsigned i=0; i<g->bitmap.width; i++) {
                int xx=x+g->bitmap_left+(int)i;
                if (xx>=0 && xx<max_width) row[xx]=0xffffffu | ((Uint32)g->bitmap.buffer[y*g->bitmap.pitch+i]<<24);
            }
        }
        x+=g->advance.x>>6;
    }
    SDL_free(chars);
    out.texture=SDL_CreateTextureFromSurface(v->r,surface);
    out.w=x<max_width?x:max_width; out.h=surface->h;
    SDL_FreeSurface(surface);
    return out;
}
static void label(struct view *v,struct label l,int x,int y,int red,int green,int blue) {
    if (!l.texture) return;
    SDL_Rect src={0,0,l.w,l.h},dst={x,y,l.w,l.h};
    SDL_SetTextureColorMod(l.texture,red,green,blue);
    SDL_RenderCopy(v->r,l.texture,&src,&dst);
}
static void stamp(char *buf,size_t cap,int64_t seconds) {
    snprintf(buf,cap,"%lld:%02lld",(long long)(seconds/60),(long long)(seconds%60));
}
static int64_t position(struct player *p) {
    int64_t queued=SDL_GetQueuedAudioSize(p->audio)/(sizeof(int16_t)*p->channels);
    return p->cursor>queued ? p->cursor-queued : 0;
}
static int open_audio(struct player *p) {
    int encoding;
    if (mpg123_getformat(p->decoder,&p->rate,&p->channels,&encoding)!=MPG123_OK ||
        encoding!=MPG123_ENC_SIGNED_16 || p->rate<=0 || p->channels<1 || p->channels>2) return -1;
    SDL_AudioSpec want={0};
    want.freq=(int)p->rate; want.channels=(Uint8)p->channels; want.format=AUDIO_S16SYS; want.samples=1024;
    p->audio=SDL_OpenAudioDevice(NULL,0,&want,NULL,0);
    if (!p->audio) return -1;
    SDL_PauseAudioDevice(p->audio,p->paused);
    return 0;
}
static int fill_audio(struct player *p) {
    int16_t pcm[4096];
    while (!p->ended && SDL_GetQueuedAudioSize(p->audio)<(unsigned)p->rate*p->channels*sizeof(int16_t)/8) {
        size_t bytes=0;
        int rc=mpg123_read(p->decoder,(unsigned char *)pcm,sizeof pcm,&bytes);
        if (rc==MPG123_NEW_FORMAT) {
            SDL_CloseAudioDevice(p->audio); p->audio=0;
            if (open_audio(p)) return -1;
        } else if (rc==MPG123_DONE) { p->ended=1; }
        else if (rc!=MPG123_OK) return -1;
        size_t count=bytes/sizeof(int16_t);
        if (count) {
            int peak=1;
            for (size_t i=0;i<count;i++) { int a=abs((int)pcm[i]); if (a>peak) peak=a; }
            float gain=fminf(2.0f,31500.f/peak);
            p->gain=gain<p->gain?gain:fminf(gain,p->gain+.08f);
            for (size_t i=0;i<count;i++) pcm[i]=(int16_t)(pcm[i]*p->gain);
            for (size_t i=0;i+(size_t)p->channels<=count;i+=p->channels) {
                float sum=0;
                for (int c=0;c<p->channels;c++) sum+=pcm[i+c];
                p->samples[(p->cursor++)&(RING-1)]=sum/(32768.f*p->channels);
            }
            if (SDL_QueueAudio(p->audio,pcm,(Uint32)bytes)) return -1;
        }
    }
    return 0;
}
static void seek_to(struct player *p,int64_t frame) {
    if (frame<0) frame=0;
    if (p->duration>0 && frame>=p->duration) frame=p->duration-1;
    int64_t actual=mpg123_seek(p->decoder,frame,SEEK_SET);
    if (actual<0) return;
    SDL_ClearQueuedAudio(p->audio);
    memset(p->samples,0,sizeof p->samples); memset(p->trail,0,sizeof p->trail);
    p->cursor=actual; p->ended=0;
}
static void spectrum(struct player *p) {
    float re[FFT],im[FFT]={0};
    int64_t end=position(p);
    for (unsigned i=0,j=0;i<FFT;i++) {
        re[j]=(end-FFT+i<0?0:p->samples[(end-FFT+i)&(RING-1)])*p->window[i];
        unsigned bit=FFT>>1;
        while (bit && (j&bit)) { j^=bit; bit>>=1; } j^=bit;
    }
    for (unsigned span=2;span<=FFT;span*=2) {
        float angle=-6.28318531f/span,dr=cosf(angle),di=sinf(angle);
        for (unsigned base=0;base<FFT;base+=span) {
            float cr=1,ci=0;
            for (unsigned k=0;k<span/2;k++) {
                unsigned a=base+k,b=a+span/2;
                float r=cr*re[b]-ci*im[b],i=cr*im[b]+ci*re[b];
                re[b]=re[a]-r; im[b]=im[a]-i; re[a]+=r; im[a]+=i;
                float next=cr*dr-ci*di; ci=cr*di+ci*dr; cr=next;
            }
        }
    }
    unsigned prev=p->row; p->row=(p->row+1)%DEPTH;
    for (int i=0;i<BANDS;i++) {
        int lo=(int)powf(FFT*.42f,(float)i/BANDS),hi=(int)powf(FFT*.42f,(float)(i+1)/BANDS);
        float mag=0;
        for (int k=lo;k<=hi;k++) mag=fmaxf(mag,re[k]*re[k]+im[k]*im[k]);
        float level=fminf(1,log1pf(sqrtf(mag))*.21f);
        p->trail[p->row][i]=fmaxf(level,p->trail[prev][i]*.82f);
    }
}
static void dot(SDL_Renderer *r,int x,int y,int radius) {
    for (int j=-radius;j<=radius;j++) {
        int w=(int)sqrtf((float)(radius*radius-j*j)); SDL_RenderDrawLine(r,x-w,y+j,x+w,y+j);
    }
}
static void render(struct view *v,struct player *p) {
    SDL_Renderer *r=v->r;
    for (int y=0;y<H;y++) {
        float t=(float)y/H;
        color(r,12+11*t,16-4*t,34+8*t); SDL_RenderDrawLine(r,0,y,W,y);
    }
    /* A history of the audible spectrum moves toward the horizon. The
       front ridge retains narrow peaks; the older traces drift to violet. */
    for (int d=DEPTH-1;d>=0;d--) {
        float t=1.f-(float)d/(DEPTH-1),perspective=.57f+.43f*t;
        int horizon=176+(int)(139*t*t);
        unsigned row=(p->row+DEPTH-(unsigned)d)%DEPTH;
        SDL_Point line[BANDS];
        for (int k=0;k<BANDS;k++) {
            line[k].x=W/2+(int)((k/(float)(BANDS-1)-.5f)*580*perspective);
            line[k].y=horizon-(int)((22+79*t)*p->trail[row][k]);
        }
        color(r,67+85*(1-t),45+160*t,136+96*t); SDL_RenderDrawLines(r,line,BANDS);
        if (d==0) {
            for (int k=0;k<BANDS;k++) line[k].y--;
            color(r,133,255,232); SDL_RenderDrawLines(r,line,BANDS);
        }
    }
    label(v,v->title,30,12,243,245,255); label(v,v->artist,32,52,171,180,207);
    int sec=(int)(position(p)/p->rate);
    if (v->second!=sec) {
        char now[32],length[32]="--:--",clock[72];
        stamp(now,sizeof now,sec);
        if (p->duration>0) stamp(length,sizeof length,p->duration/p->rate);
        snprintf(clock,sizeof clock,"%s  /  %s",now,length);
        SDL_DestroyTexture(v->time.texture); v->time=text(v,clock,18,240); v->second=sec;
    }
    if (v->paused!=p->paused) {
        SDL_DestroyTexture(v->mode.texture); v->mode=text(v,p->paused?"Paused":"Playing",17,120); v->paused=p->paused;
    }
    color(r,100,246,210); dot(r,36,356,4);
    label(v,v->mode,49,340,171,224,216); label(v,v->time,W-31-v->time.w,340,222,227,250);
    int x=32+(p->duration>0?(int)(576*fmin(1.,(double)position(p)/p->duration)):0);
    SDL_Rect rail={32,382,576,4},fill={32,382,x-32,4};
    color(r,53,54,82); SDL_RenderFillRect(r,&rail); color(r,100,246,210); SDL_RenderFillRect(r,&fill); dot(r,x,384,6);
    int bx[]={31,185,337,503};
    const int tint[][3]={{108,227,193},{150,176,255},{150,176,255},{255,161,174}};
    for (int i=0;i<4;i++) {
        if (i==v->focus) {
            SDL_Rect focus={bx[i]-8,411,i==3?124:148,50};
            color(r,46,71,98); SDL_RenderFillRect(r,&focus);
            color(r,133,255,232); SDL_RenderDrawRect(r,&focus);
        }
        color(r,tint[i][0],tint[i][1],tint[i][2]); dot(r,bx[i]+10,437,10);
        color(r,18,21,38);
        int cx=bx[i]+10;
        if (i==0) {
            if (p->paused) { for(int j=-4;j<=4;j++) SDL_RenderDrawLine(r,cx-2,437+j,cx+3-abs(j),437+j); }
            else { SDL_Rect a={cx-4,433,2,8},b={cx+2,433,2,8}; SDL_RenderFillRect(r,&a); SDL_RenderFillRect(r,&b); }
        } else if (i==3) {
            SDL_RenderDrawLine(r,cx-3,434,cx+3,440); SDL_RenderDrawLine(r,cx+3,434,cx-3,440);
        } else {
            int sign=i==1?-1:1;
            SDL_RenderDrawLine(r,cx+3*sign,437,cx-2*sign,433); SDL_RenderDrawLine(r,cx+3*sign,437,cx-2*sign,441);
        }
        label(v,v->buttons[i],bx[i]+27,421,223,226,243);
    }
    SDL_RenderPresent(r);
}
int main(int argc,char **argv) {
    if (argc!=4) return 2;
    static struct player p;
    struct view v={.second=-1,.paused=-1};
    int rc=1;
    if (SDL_Init(SDL_INIT_VIDEO|SDL_INIT_AUDIO|SDL_INIT_TIMER) || mpg123_init()!=MPG123_OK) return 1;
    SDL_Window *win=SDL_CreateWindow("MixOS Music",0,0,atoi(argv[2]),atoi(argv[3]),SDL_WINDOW_BORDERLESS);
    if (!win || !(v.r=SDL_CreateRenderer(win,-1,SDL_RENDERER_SOFTWARE))) goto done;
    SDL_RenderSetLogicalSize(v.r,W,H);
    if (FT_Init_FreeType(&v.ft) || FT_New_Face(v.ft,"/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",0,&v.face)) goto done;
    p.decoder=mpg123_new(NULL,NULL);
    if (!p.decoder) goto done;
    mpg123_format_none(p.decoder);
    const long *rates; size_t count; mpg123_rates(&rates,&count);
    for (size_t i=0;i<count;i++) mpg123_format(p.decoder,rates[i],MPG123_MONO|MPG123_STEREO,MPG123_ENC_SIGNED_16);
    if (mpg123_open(p.decoder,argv[1])!=MPG123_OK || open_audio(&p)) goto done;
    p.duration=mpg123_length(p.decoder); p.gain=2;
    for(int i=0;i<FFT;i++) p.window[i]=.5f-.5f*cosf(6.28318531f*i/(FFT-1));
    const char *base=strrchr(argv[1],'/'); char *filename=strdup(base?base+1:argv[1]);
    if (!filename) goto done;
    char *ext=strrchr(filename,'.'); if (ext) *ext=0;
    mpg123_id3v1 *v1=NULL; mpg123_id3v2 *id=NULL; mpg123_id3(p.decoder,&v1,&id);
    v.title=text(&v,id && id->title && id->title->fill>1?id->title->p:filename,32,579);
    v.artist=text(&v,id && id->artist && id->artist->fill>1?id->artist->p:"",16,565);
    free(filename);
    const char *hints[]={"Play/Pause","-10 sec","+10 sec","Close"};
    for (int i=0;i<4;i++) v.buttons[i]=text(&v,hints[i],15,128);
    rc=0;
    int running=1;
    while (running) {
        Uint32 start=SDL_GetTicks();
        SDL_Event e;
        while (SDL_PollEvent(&e)) {
            if (e.type==SDL_QUIT) running=0;
            if (e.type==SDL_MOUSEBUTTONDOWN && e.button.y>=367 && e.button.y<=402 && p.duration>0)
                seek_to(&p,(int64_t)((e.button.x-32)/576.*p.duration));
            if (e.type!=SDL_KEYDOWN) continue;
            switch (e.key.keysym.sym) {
            case SDLK_ESCAPE: case SDLK_q: running=0; break;
            case SDLK_LEFT: case SDLK_UP: v.focus=(v.focus+3)%4; break;
            case SDLK_RIGHT: case SDLK_DOWN: v.focus=(v.focus+1)%4; break;
            case SDLK_RETURN: case SDLK_SPACE:
                if (e.key.repeat) break;
                switch (v.focus) {
                case 0: p.paused=!p.paused; SDL_PauseAudioDevice(p.audio,p.paused); break;
                case 1: seek_to(&p,position(&p)-10*p.rate); break;
                case 2: seek_to(&p,position(&p)+10*p.rate); break;
                case 3: running=0; break;
                }
                break;
            }
        }
        if (!running) break;
        if (!p.paused) {
            if (fill_audio(&p)) { rc=1; break; }
            spectrum(&p);
            if (p.ended && !SDL_GetQueuedAudioSize(p.audio)) break;
        }
        render(&v,&p);
        Uint32 elapsed=SDL_GetTicks()-start;
        if (elapsed<32) SDL_Delay(32-elapsed);
    }
done:
    if (rc) fprintf(stderr,"MixOS Music: %s / %s\n",SDL_GetError(),p.decoder?mpg123_strerror(p.decoder):"decoder unavailable");
    if (p.audio) SDL_CloseAudioDevice(p.audio);
    if (p.decoder) mpg123_delete(p.decoder);
    mpg123_exit();
    if (v.face) FT_Done_Face(v.face);
    if (v.ft) FT_Done_FreeType(v.ft);
    SDL_DestroyRenderer(v.r); SDL_DestroyWindow(win); SDL_Quit();
    return rc;
}
