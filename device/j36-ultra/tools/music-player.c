/* SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later */
#define _FILE_OFFSET_BITS 64
#include <SDL.h>
#include <mpg123.h>
#include <libavformat/avio.h>
#include <libavutil/error.h>
#include <ft2build.h>
#include FT_FREETYPE_H
#include <math.h>
#include "media-controls.h"
#include "media-audio.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { FFT=1024, BANDS=56, RING=32768 };
struct player {
    mpg123_handle *decoder;
    SDL_AudioDeviceID audio;
    SDL_AudioStream *converter;
    long rate;
    int channels;
    int64_t duration, cursor;
    float gain, samples[RING], window[FFT], levels[BANDS];
    int paused, ended;
};
struct label { SDL_Texture *texture; int w,h; };
struct view {
    SDL_Renderer *r;
    FT_Library ft;
    FT_Face face;
    struct label title, artist, elapsed_label, duration_label, mode, eyebrow, format, meter_label;
    int64_t second, total;
    int status, focus, w, h, scrubbing, preview_x;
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
    bool ellipsis=false;
    int ellipsis_width=FT_Load_Char(v->face,0x2026,FT_LOAD_RENDER) ? 0 : (int)(v->face->glyph->advance.x>>6);
    for (const Uint32 *p=chars; *p && x<max_width; ++p) {
        if (FT_Load_Char(v->face,*p,FT_LOAD_RENDER)) continue;
        FT_GlyphSlot g=v->face->glyph;
        int advance=g->advance.x>>6;
        if (*p!=0x2026 && x+advance+((p[1] && ellipsis_width>0)?ellipsis_width:0)>max_width) {
            if (ellipsis_width<=0 || FT_Load_Char(v->face,0x2026,FT_LOAD_RENDER)) break;
            ellipsis=true;
            g=v->face->glyph;
            advance=g->advance.x>>6;
        }
        for (unsigned y=0; y<g->bitmap.rows; y++) {
            int yy=size-g->bitmap_top+(int)y;
            if (yy<0 || yy>=surface->h) continue;
            Uint32 *row=(Uint32 *)((char *)surface->pixels+yy*surface->pitch);
            for (unsigned i=0; i<g->bitmap.width; i++) {
                int xx=x+g->bitmap_left+(int)i;
                if (xx>=0 && xx<max_width) row[xx]=0xffffffu | ((Uint32)g->bitmap.buffer[y*g->bitmap.pitch+i]<<24);
            }
        }
        x+=advance;
        if (ellipsis) break;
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
    if (seconds>=3600)
        snprintf(buf,cap,"%lld:%02lld:%02lld",(long long)(seconds/3600),(long long)(seconds/60%60),(long long)(seconds%60));
    else snprintf(buf,cap,"%lld:%02lld",(long long)(seconds/60),(long long)(seconds%60));
}
static int64_t position(struct player *p) {
    int64_t frames=SDL_GetQueuedAudioSize(p->audio)/(sizeof(int16_t)*DIAMOND_OUTPUT_CHANNELS);
    int64_t queued=frames*p->rate/DIAMOND_OUTPUT_RATE;
    return p->cursor>queued ? p->cursor-queued : 0;
}
static int open_audio(struct player *p) {
    int encoding;
    if (mpg123_getformat(p->decoder,&p->rate,&p->channels,&encoding)!=MPG123_OK ||
        encoding!=MPG123_ENC_SIGNED_16 || p->rate<=0 || p->channels<1 || p->channels>2) return -1;
    if (!p->audio) p->audio=open_media_audio(1024);
    if (!p->audio) return -1;
    p->converter=SDL_NewAudioStream(AUDIO_S16SYS,p->channels,p->rate,AUDIO_S16SYS,DIAMOND_OUTPUT_CHANNELS,DIAMOND_OUTPUT_RATE);
    return p->converter ? 0 : -1;
}
static int queue_converted(struct player *p) {
    int16_t pcm[4096];
    int bytes;
    while ((bytes=SDL_AudioStreamGet(p->converter,pcm,sizeof pcm))>0)
        if (SDL_QueueAudio(p->audio,pcm,(Uint32)bytes)) return -1;
    return bytes;
}
static int finish_format(struct player *p) {
    if (SDL_AudioStreamFlush(p->converter) || queue_converted(p)) return -1;
    SDL_FreeAudioStream(p->converter);
    p->converter=NULL;
    return 0;
}
static int fill_audio(struct player *p) {
    int16_t pcm[4096];
    while (!p->ended && SDL_GetQueuedAudioSize(p->audio)<DIAMOND_OUTPUT_RATE*DIAMOND_OUTPUT_CHANNELS*sizeof(int16_t)/4) {
        size_t bytes=0;
        int rc=mpg123_read(p->decoder,(unsigned char *)pcm,sizeof pcm,&bytes);
        if (rc==MPG123_NEW_FORMAT) {
            if (finish_format(p) || open_audio(p)) return -1;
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
            if (SDL_AudioStreamPut(p->converter,pcm,(int)bytes)) return -1;
        }
        if (p->ended && SDL_AudioStreamFlush(p->converter)) return -1;
        if (queue_converted(p)) return -1;
    }
    if (!p->paused && SDL_GetAudioDeviceStatus(p->audio)==SDL_AUDIO_PAUSED) SDL_PauseAudioDevice(p->audio,0);
    return 0;
}
static bool seek_to(struct player *p,int64_t frame) {
    if (frame<0) frame=0;
    if (p->duration>0 && frame>=p->duration) frame=p->duration-1;
    int64_t actual=mpg123_seek(p->decoder,frame,SEEK_SET);
    if (actual<0) return false;
    SDL_PauseAudioDevice(p->audio,1);
    SDL_ClearQueuedAudio(p->audio);
    SDL_AudioStreamClear(p->converter);
    memset(p->samples,0,sizeof p->samples); memset(p->levels,0,sizeof p->levels);
    p->cursor=actual; p->ended=0;
    return true;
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
    for (int i=0;i<BANDS;i++) {
        int lo=(int)powf(FFT*.42f,(float)i/BANDS),hi=(int)powf(FFT*.42f,(float)(i+1)/BANDS);
        float mag=0;
        for (int k=lo;k<=hi;k++) mag=fmaxf(mag,re[k]*re[k]+im[k]*im[k]);
        float level=fminf(1,log1pf(sqrtf(mag))*.21f);
        p->levels[i]=fmaxf(level,p->levels[i]*.82f);
    }
}
static void sdl_button_span(void *surface,int x,int y,int width,unsigned rgb)
{
    SDL_Renderer *r=surface;
    color(r,rgb>>16,(rgb>>8)&255,rgb&255);
    SDL_RenderDrawLine(r,x,y,x+width-1,y);
}
static void dot(SDL_Renderer *r,int x,int y,int radius) {
    for (int j=-radius;j<=radius;j++) {
        int w=(int)sqrtf((float)(radius*radius-j*j)); SDL_RenderDrawLine(r,x-w,y+j,x+w,y+j);
    }
}
static struct media_rect seek_rail(const struct view *v) {
    struct media_controls c=media_controls_layout(v->w,v->h);
    return (struct media_rect){34,c.panel.y-46,v->w-68,6};
}
static bool seek_at(const struct view *v,int x,int y) {
    struct media_rect rail=seek_rail(v);
    return media_contains((struct media_rect){rail.x-12,rail.y-15,rail.w+24,36},x,y);
}
static int64_t seek_frame(const struct view *v,const struct player *p,int x) {
    struct media_rect rail=seek_rail(v);
    return (int64_t)(media_clamp_seek(x,rail.x,rail.w)/(double)rail.w*p->duration);
}
enum { LOADING, PLAYING, PAUSED, ENDED };
static bool at_end(struct player *p) {
    return p->audio && p->ended && !SDL_GetQueuedAudioSize(p->audio);
}
static void replace_label(struct view *v,struct label *target,const char *s,int size,int width) {
    SDL_DestroyTexture(target->texture); *target=text(v,s,size,width);
}
static void render(struct view *v,struct player *p) {
    SDL_Renderer *r=v->r;
    int w=v->w,h=v->h;
    struct media_rect rail=seek_rail(v);
    int meter_top=132,meter_height=rail.y-meter_top-46;
    color(r,9,15,24); SDL_RenderClear(r);
    /* Metadata, inset spectrum panel, then the transport. Rounded geometry
     * shares a single painter with the compositor's native video transport. */
    label(v,v->eyebrow,34,27,135,233,218);
    label(v,v->format,w-34-v->format.w,28,143,164,185);
    label(v,v->title,32,47,242,247,251);
    label(v,v->artist,34,89,153,171,190);
    media_round_rect(r,sdl_button_span,(struct media_rect){32,meter_top,w-64,meter_height},20,0x233447);
    media_round_rect(r,sdl_button_span,(struct media_rect){33,meter_top+1,w-66,meter_height-2},19,0x101c2a);
    label(v,v->meter_label,52,meter_top+13,153,180,202);
    int graph_x=53,graph_w=w-106;
    int axis=meter_top+(meter_height+31)/2;
    int amplitude=(meter_height-54)/2;
    for (int i=1;i<=3;++i) {
        color(r,24,43,60);
        int above=axis+i*amplitude/4, below=axis-i*amplitude/4;
        SDL_RenderDrawLine(r,graph_x,above,graph_x+graph_w,above);
        SDL_RenderDrawLine(r,graph_x,below,graph_x+graph_w,below);
    }
    for (int k=0;k<BANDS;++k) {
        int x=graph_x+k*graph_w/BANDS,bar=(k+1)*graph_w/BANDS-k*graph_w/BANDS-2;
        int y=2+(int)(p->levels[k]*(amplitude-2));
        SDL_Rect above={x,axis-y,bar,y},below={x,axis+1,bar,y};
        color(r,34,84,95); SDL_RenderFillRect(r,&below);
        color(r,76+(int)(40*p->levels[k]),189+(int)(48*p->levels[k]),180+(int)(33*p->levels[k]));
        SDL_RenderFillRect(r,&above);
    }
    bool known=p->rate>0 && p->duration>0;
    int64_t sample=p->audio && p->rate>0 ? position(p) : 0;
    if (v->scrubbing && known) sample=seek_frame(v,p,v->preview_x);
    if (known && sample>p->duration) sample=p->duration;
    int64_t second=p->rate>0?sample/p->rate:0, total=known?p->duration/p->rate:-1;
    if (v->second!=second) {
        char time[32]; stamp(time,sizeof time,second);
        replace_label(v,&v->elapsed_label,time,15,100); v->second=second;
    }
    if (v->total!=total) {
        char time[32]="--:--";
        if (known) stamp(time,sizeof time,total);
        replace_label(v,&v->duration_label,time,15,100); v->total=total;
    }
    int status=!p->audio?LOADING : at_end(p)?ENDED : p->paused?PAUSED : PLAYING;
    if (v->status!=status) {
        static const char *const names[]={"Opening audio","Playing","Paused","Track complete"};
        replace_label(v,&v->mode,names[status],15,160); v->status=status;
    }
    color(r,status==PLAYING?108:135,status==PLAYING?234:157,status==PLAYING?212:173);
    dot(r,39,rail.y-19,4);
    label(v,v->mode,51,rail.y-31,181,210,225);
    media_round_rect(r,sdl_button_span,rail,3,0x34475a);
    int filled=known?(int)(rail.w*(sample/(double)p->duration)):0;
    struct media_rect played={rail.x,rail.y,filled,rail.h};
    media_round_rect(r,sdl_button_span,played,3,0x84e3d2);
    if (known) {
        color(r,224,255,248); dot(r,rail.x+filled,rail.y+3,v->scrubbing?8:6);
    }
    label(v,v->elapsed_label,rail.x,rail.y+8,208,223,235);
    label(v,v->duration_label,w-rail.x-v->duration_label.w,rail.y+8,143,164,185);
    draw_media_controls(r,sdl_button_span,w,h,v->focus,status!=PLAYING,known);
    SDL_RenderPresent(r);
}
static bool activate(struct player *p,int action) {
    switch (action) {
    case BACKWARD: if (p->duration>0) seek_to(p,position(p)-10*p->rate); break;
    case FORWARD: if (p->duration>0) seek_to(p,position(p)+10*p->rate); break;
    case PLAY_PAUSE:
        if (at_end(p)) {
            if (seek_to(p,0)) p->paused=0;
        } else {
            p->paused=!p->paused;
            if (p->paused) SDL_PauseAudioDevice(p->audio,1);
        }
        break;
    case CLOSE: return false;
    default: break;
    }
    return true;
}
static bool pointer_event(const SDL_Event *e,const struct view *v,int *phase,int *x,int *y) {
    if (e->type==SDL_FINGERDOWN || e->type==SDL_FINGERUP || e->type==SDL_FINGERMOTION) {
        /* SDL2 logical rendering already remaps the event, including
         * letterbox offsets, but finger coordinates remain normalized. */
        *x=(int)(e->tfinger.x*v->w); *y=(int)(e->tfinger.y*v->h);
        *phase=e->type==SDL_FINGERDOWN?1 : e->type==SDL_FINGERUP?2 : 0;
        return true;
    }
    if (e->type==SDL_MOUSEMOTION) {
        if (e->motion.which==SDL_TOUCH_MOUSEID) return false;
        *x=e->motion.x; *y=e->motion.y; *phase=0; return true;
    }
    if ((e->type==SDL_MOUSEBUTTONDOWN || e->type==SDL_MOUSEBUTTONUP) &&
        e->button.which!=SDL_TOUCH_MOUSEID && e->button.button==SDL_BUTTON_LEFT) {
        *x=e->button.x; *y=e->button.y; *phase=e->type==SDL_MOUSEBUTTONDOWN?1:2; return true;
    }
    return false;
}
static ssize_t stream_read(void *data, void *out, size_t count) {
    int n=avio_read(data,out,count>INT_MAX ? INT_MAX : (int)count);
    return n==AVERROR_EOF ? 0 : n<0 ? -1 : n;
}
static off_t stream_seek(void *data, off_t offset,int whence) {
    int64_t pos=avio_seek(data,offset,whence);
    return pos<0 ? -1 : (off_t)pos;
}
int main(int argc,char **argv) {
    if (argc!=4 && argc!=5) return 2;
    AVIOContext *stream=NULL;
    static struct player p;
    struct view v={.second=-1,.total=-2,.status=-1,.focus=PLAY_PAUSE,.w=640,.h=480};
    int rc=1;
    if (SDL_Init(SDL_INIT_VIDEO|SDL_INIT_TIMER) || mpg123_init()!=MPG123_OK) return 1;
    int width=atoi(argv[2]),height=atoi(argv[3]);
    SDL_Window *win=NULL;
    if (width<2 || height<2 || width>4096 || height>4096) goto done;
    if (height>width) { v.w=540; v.h=760; }
    SDL_SetHint(SDL_HINT_TOUCH_MOUSE_EVENTS,"0");
    SDL_SetHint(SDL_HINT_MOUSE_TOUCH_EVENTS,"0");
    win=SDL_CreateWindow("Diamond Music",0,0,width,height,SDL_WINDOW_BORDERLESS);
    if (!win || !(v.r=SDL_CreateRenderer(win,-1,SDL_RENDERER_SOFTWARE))) goto done;
    SDL_RenderSetLogicalSize(v.r,v.w,v.h);
    if (FT_Init_FreeType(&v.ft) || FT_New_Face(v.ft,"/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",0,&v.face)) goto done;
    const char *name=argc==5?argv[4]:argv[1];
    const char *base=strrchr(name,'/'); char *filename=strdup(base?base+1:name);
    if (!filename) goto done;
    char *ext=strrchr(filename,'.'); if (ext) *ext=0;
    v.eyebrow=text(&v,"DIAMOND MUSIC",13,180);
    v.meter_label=text(&v,"SPECTRUM",12,180);
    v.title=text(&v,*filename?filename:"Untitled track",31,v.w-66);
    v.artist=text(&v,"Local audio",16,v.w-68);
    free(filename);
    render(&v,&p);
    if (SDL_InitSubSystem(SDL_INIT_AUDIO)) goto done;
    p.decoder=mpg123_new(NULL,NULL);
    if (!p.decoder) goto done;
    mpg123_format_none(p.decoder);
    const long *rates; size_t count; mpg123_rates(&rates,&count);
    for (size_t i=0;i<count;i++) mpg123_format(p.decoder,rates[i],MPG123_MONO|MPG123_STEREO,MPG123_ENC_SIGNED_16);
    if (!strncmp(argv[1],"http://127.0.0.1:",17)) {
        if (avio_open(&stream,argv[1],AVIO_FLAG_READ)<0 ||
            mpg123_replace_reader_handle(p.decoder,stream_read,stream_seek,NULL)!=MPG123_OK ||
            mpg123_open_handle(p.decoder,stream)!=MPG123_OK) goto done;
    } else if (mpg123_open(p.decoder,argv[1])!=MPG123_OK) goto done;
    if (open_audio(&p)) goto done;
    p.duration=mpg123_length(p.decoder); p.gain=2;
    for(int i=0;i<FFT;i++) p.window[i]=.5f-.5f*cosf(6.28318531f*i/(FFT-1));
    mpg123_id3v1 *v1=NULL; mpg123_id3v2 *id=NULL; mpg123_id3(p.decoder,&v1,&id);
    if (id && id->title && id->title->fill>1) {
        replace_label(&v,&v.title,id->title->p,31,v.w-66);
    }
    if (id && id->artist && id->artist->fill>1)
        replace_label(&v,&v.artist,id->artist->p,16,v.w-68);
    char format[64];
    snprintf(format,sizeof format,"MP3  /  %ld.%ld kHz  /  %s",p.rate/1000,(p.rate%1000)/100,p.channels==1?"Mono":"Stereo");
    v.format=text(&v,format,13,v.w-246);
    v.second=-1;
    rc=0;
    bool running=true;
    int pressed=-1;
    SDL_FingerID touch=0;
    bool touching=false;
    while (running) {
        Uint32 start=SDL_GetTicks();
        SDL_Event e;
        while (SDL_PollEvent(&e)) {
            if (e.type==SDL_QUIT || (e.type==SDL_WINDOWEVENT && e.window.event==SDL_WINDOWEVENT_CLOSE)) running=false;
            if (e.type==SDL_WINDOWEVENT && e.window.event==SDL_WINDOWEVENT_FOCUS_LOST) {
                pressed=-1; v.scrubbing=false; touching=false;
            }
            bool finger=e.type==SDL_FINGERDOWN || e.type==SDL_FINGERUP || e.type==SDL_FINGERMOTION;
            if (finger) {
                if (e.type==SDL_FINGERDOWN && !touching) { touch=e.tfinger.fingerId; touching=true; }
                if (!touching || touch!=e.tfinger.fingerId) continue;
            } else if (touching && (e.type==SDL_MOUSEMOTION || e.type==SDL_MOUSEBUTTONDOWN || e.type==SDL_MOUSEBUTTONUP)) continue;
            int phase,x,y;
            if (pointer_event(&e,&v,&phase,&x,&y)) {
                int hit=media_action_at(media_controls_layout(v.w,v.h),x,y);
                if (phase==1) {
                    pressed=hit;
                    if (hit>=0) v.focus=hit;
                    v.scrubbing=p.duration>0 && seek_at(&v,x,y);
                } else if (phase==2) {
                    if (v.scrubbing) seek_to(&p,seek_frame(&v,&p,x));
                    else if (pressed>=0 && pressed==hit) running=activate(&p,hit);
                    if (finger) touching=false;
                    v.scrubbing=false; pressed=-1;
                }
                if (v.scrubbing) v.preview_x=x;
            }
            if (e.type!=SDL_KEYDOWN || e.key.repeat) continue;
            switch (e.key.keysym.sym) {
            case SDLK_ESCAPE: case SDLK_q: running=false; break;
            case SDLK_LEFT: case SDLK_UP: v.focus=(v.focus+MEDIA_ACTIONS-1)%MEDIA_ACTIONS; break;
            case SDLK_RIGHT: case SDLK_DOWN: v.focus=(v.focus+1)%MEDIA_ACTIONS; break;
            case SDLK_p: running=activate(&p,PLAY_PAUSE); break;
            case SDLK_RETURN: case SDLK_SPACE: running=activate(&p,v.focus); break;
            }
        }
        if (!running) break;
        if (!p.paused && !at_end(&p)) {
            if (fill_audio(&p)) { rc=1; break; }
            spectrum(&p);
        } else if (at_end(&p)) {
            memset(p.levels,0,sizeof p.levels);
        }
        render(&v,&p);
        Uint32 elapsed=SDL_GetTicks()-start;
        if (elapsed<32) SDL_Delay(32-elapsed);
    }

done:
    if (rc) fprintf(stderr,"Diamond Music: %s / %s\n",SDL_GetError(),p.decoder?mpg123_strerror(p.decoder):"decoder unavailable");
    if (p.audio) SDL_CloseAudioDevice(p.audio);
    if (p.converter) SDL_FreeAudioStream(p.converter);
    if (p.decoder) mpg123_delete(p.decoder);
    if (stream) avio_closep(&stream);
    mpg123_exit();
    if (v.face) FT_Done_Face(v.face);
    if (v.ft) FT_Done_FreeType(v.ft);
    SDL_DestroyRenderer(v.r); SDL_DestroyWindow(win); SDL_Quit();
    return rc;
}
