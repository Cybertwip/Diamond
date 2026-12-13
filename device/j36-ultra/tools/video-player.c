// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include "media-audio.h"
#include "media-controls.h"
#include <SDL.h>
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libswscale/swscale.h>
#include <libavutil/cpu.h>
#include <limits.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <unistd.h>

#include "video-scale.h"
#include "video-scanout.h"
#include <sys/stat.h>

#define FRAME_CAPACITY 12

struct picture { AVFrame *frame; double pts; };

struct video {
    AVFormatContext *file;
    AVCodecContext *codec;
    AVStream *track;
    struct SwsContext *scaler;
    double origin, duration, clock;
    SDL_mutex *lock;
    SDL_atomic_t stop, eof, read_error;
    struct picture queue[FRAME_CAPACITY];
    unsigned head, count, capacity;
    SDL_atomic_t gpu_yuv;
    SDL_cond *space;
    enum AVPixelFormat format;
    int width,height;
};

static int interrupted(void *v) {return SDL_AtomicGet(&((struct video*)v)->stop);}
static double reference(struct video *v) {
    SDL_LockMutex(v->lock); double sec=v->clock; SDL_UnlockMutex(v->lock); return sec;
}

static int decode_video(void *opaque) {
    struct video *v=opaque;
    AVPacket *pkt=av_packet_alloc();
    AVFrame *in=av_frame_alloc(),*screen=av_frame_alloc();
    if (!pkt || !in || !screen) goto done;
    bool drain=false, need_packet=true;
    double last=-10, next_jump=0;
    int64_t resume_key=AV_NOPTS_VALUE;
    while (!interrupted(v)) {
        int rc=avcodec_receive_frame(v->codec,in);
        if (rc==AVERROR(EAGAIN)) {
            if (drain) break;
            if (need_packet) {
                do {
                    av_packet_unref(pkt);
                    rc=av_read_frame(v->file,pkt);
                } while (rc>=0 && (pkt->stream_index!=v->track->index ||
                    (resume_key!=AV_NOPTS_VALUE && (!(pkt->flags&AV_PKT_FLAG_KEY) ||
                     (pkt->dts!=AV_NOPTS_VALUE && pkt->dts<resume_key)))) && !interrupted(v));
                if (rc==AVERROR(EAGAIN) || rc==AVERROR(EINTR)) { SDL_Delay(4); continue; }
                if (rc<0) {
                    int error=v->file->pb && v->file->pb->error<0 ? v->file->pb->error : rc;
                    if (error!=AVERROR_EOF && !interrupted(v)) SDL_AtomicSet(&v->read_error,error);
                    avcodec_send_packet(v->codec,NULL); drain=true; continue;
                }
                if (resume_key!=AV_NOPTS_VALUE) {
                    avcodec_flush_buffers(v->codec);
                    resume_key=AV_NOPTS_VALUE;
                }
            }
            rc=avcodec_send_packet(v->codec,pkt);
            need_packet=rc!=AVERROR(EAGAIN);
            continue;
        }
        if (rc<0) break;
        double pts=in->best_effort_timestamp==AV_NOPTS_VALUE ? (last<0 ? reference(v) : last+1./30) :
            in->best_effort_timestamp*av_q2d(v->track->time_base)-v->origin;
        double clock=reference(v);
        // Never hold up audio behind a full video packet queue. When decode
        // falls behind, resume at a nearby independently decodable picture.
        if (clock-pts>.28 && clock>=next_jump) {
            int64_t ts=(int64_t)((v->origin+clock)/av_q2d(v->track->time_base));
            int index=av_index_search_timestamp(v->track,ts,AVSEEK_FLAG_BACKWARD);
            const AVIndexEntry *key=index>=0 ? avformat_index_get_entry(v->track,index) : NULL;
            if (key && pkt->dts!=AV_NOPTS_VALUE && pkt->dts<key->timestamp &&
                (key->flags & AVINDEX_KEYFRAME) && key->timestamp<=ts &&
                key->timestamp*av_q2d(v->track->time_base)-v->origin>pts+.15) {
                // Keep reading sequentially. Seeking the buffered input here
                // discards read-ahead and repeatedly traverses the same GOP.
                resume_key=key->timestamp;
                next_jump=clock+.35;
            }
            if (resume_key!=AV_NOPTS_VALUE) continue;
        }
        // Converting pictures between 30 Hz presentation slots consumes time
        // needed for reference-frame decode on a 60 Hz source.
        if (pts-last<1./30-.002 && pts>=last && pts>=clock-.04) continue;
        SDL_LockMutex(v->lock);
        while (v->count == v->capacity && !interrupted(v))
            SDL_CondWait(v->space,v->lock);
        SDL_UnlockMutex(v->lock);
        if (interrupted(v)) break;
        bool yuv=SDL_AtomicGet(&v->gpu_yuv) && in->format==AV_PIX_FMT_YUV420P &&
            in->colorspace!=AVCOL_SPC_BT2020_NCL && in->colorspace!=AVCOL_SPC_BT2020_CL;
        screen->format=yuv ? AV_PIX_FMT_YUV420P : v->format;
        screen->width=v->width;
        screen->height=v->height;
        screen->colorspace=in->colorspace;
        screen->color_range=in->color_range;
        if (av_frame_get_buffer(screen,32)<0) break;
        if (!(yuv ? reduce_yuv(in,screen) : scale_scanout(in,screen))) {
            v->scaler=sws_getCachedContext(v->scaler,in->width,in->height,in->format,
                v->width,v->height,screen->format,SWS_FAST_BILINEAR,NULL,NULL,NULL);
            if (!v->scaler) break;
            if (sws_scale(v->scaler,(const uint8_t*const*)in->data,in->linesize,0,in->height,screen->data,screen->linesize)<=0) break;
        }
        AVFrame *next=av_frame_alloc();
        if (!next) break;
        av_frame_move_ref(next,screen);
        SDL_LockMutex(v->lock);
        v->queue[(v->head+v->count)%FRAME_CAPACITY]=(struct picture){next,pts};
        v->count++;
        SDL_UnlockMutex(v->lock);
        last=pts;
    }
done:
    av_packet_free(&pkt);av_frame_free(&screen);av_frame_free(&in);
    SDL_AtomicSet(&v->eof,1);
    return 0;
}

struct audio {
    SDL_AudioDeviceID device;
    pid_t child;
    int fd;
    bool eof,started;
    uint64_t bytes;
};

static void stop_audio(struct audio *a) {
    if (a->fd>=0) { close(a->fd);a->fd=-1; }
    if (a->child>0) {
        kill(a->child,SIGKILL);
        while(waitpid(a->child,NULL,0)<0 && errno==EINTR) {}
        a->child=0;
    }
    if (a->device) { SDL_PauseAudioDevice(a->device,1); SDL_ClearQueuedAudio(a->device); }
}
static bool start_audio(struct audio *a, const char *input, double seek, int stream) {
    int fd[2];char offset[48], map[32];
    snprintf(offset,sizeof offset,"%.6f",seek);
    snprintf(map,sizeof map,"0:%d",stream);
    if (pipe2(fd,O_CLOEXEC)<0) return false;
    pid_t parent=getpid();
    a->child=fork();
    if (a->child==0) {
        if (prctl(PR_SET_PDEATHSIG,SIGKILL)<0 || getppid()!=parent || dup2(fd[1],1)<0) _exit(126);
        execl("/usr/bin/ffmpeg","ffmpeg","-nostdin","-v","error","-ss",offset,"-threads","1",
              "-i",input,"-map",map,"-vn","-sn","-dn","-filter_threads","1",
              "-af","aresample=48000,volume=6dB,alimiter=limit=0.96:level=0",
              "-ac","2","-ar","48000","-f","s16le","pipe:1",(char*)NULL);
        _exit(127);
    }
    close(fd[1]);a->fd=fd[0];
    if (a->child<0 || fcntl(a->fd,F_SETFL,O_NONBLOCK)<0) {stop_audio(a);return false;}
    a->bytes=0;a->eof=false;a->started=false;
    return true;
}
static bool pump_audio(struct audio *a, uint64_t *silence, bool buffered) {
    unsigned char buf[16384];
    const unsigned frame_bytes=sizeof(int16_t)*DIAMOND_OUTPUT_CHANNELS;
    while (!a->eof && SDL_GetQueuedAudioSize(a->device)<DIAMOND_OUTPUT_RATE*frame_bytes/2) {
        ssize_t n;
        if (*silence) {
            size_t frames=*silence<sizeof buf/frame_bytes ? (size_t)*silence : sizeof buf/frame_bytes;
            n=(ssize_t)(frames*frame_bytes);memset(buf,0,(size_t)n);*silence-=frames;
        } else {
            n=read(a->fd,buf,sizeof buf);
            if (n<0 && errno==EINTR) continue;
            if (n<0 && errno==EAGAIN) break;
            if (n<0) return false;
            if (n==0) {
                int status;
                while (waitpid(a->child,&status,0)<0) if(errno!=EINTR)return false;
                a->child=0; a->eof=true;
                if(!WIFEXITED(status)||WEXITSTATUS(status)!=0) return false;
                break;
            }
        }
        if (SDL_QueueAudio(a->device,buf,(Uint32)n)<0) return false;
        a->bytes+=(uint64_t)n;
    }
    if (!a->started && buffered && (a->eof || SDL_GetQueuedAudioSize(a->device)>=DIAMOND_OUTPUT_RATE*frame_bytes/5)) {
        SDL_PauseAudioDevice(a->device,0);a->started=true;
    }
    return true;
}

static int fallback(char **argv) {
    execl("/usr/bin/ffplay","ffplay","-noborder","-left","0","-top","0","-x",argv[2],"-y",argv[3],
          "-sync","audio","-framedrop","-threads","0","-af","aresample=48000,aformat=channel_layouts=stereo,volume=6dB,alimiter=limit=0.96:level=0",
          "-loglevel","warning","-autoexit",argv[1],(char *)NULL);
    perror("Media player"); return 127;
}
static struct video_scanout *open_scanout(int width, int height) {
    const char *value=getenv("DIAMOND_VIDEO_SCANOUT_FD");
    if (!value) return MAP_FAILED;
    char *end;
    long fd=strtol(value,&end,10);
    bool valid=*value && !*end && fd>=3 && fd<=INT_MAX;
    unsetenv("DIAMOND_VIDEO_SCANOUT_FD");
    if (!valid) return MAP_FAILED;
    size_t bytes=video_mapping_size(width,height);
    struct video_scanout *scan=MAP_FAILED;
    struct stat st;
    if (!fstat((int)fd,&st) && st.st_size==(off_t)bytes)
        scan=mmap(NULL,bytes,PROT_READ|PROT_WRITE,MAP_SHARED,(int)fd,0);
    close((int)fd);
    return scan;
}
static struct media_rect video_seek_rail(int w,int h) {
    struct media_controls l=media_controls_layout(w,h);
    int gutter=w>=472?48:20;
    return (struct media_rect){gutter,l.panel.y-22,w-2*gutter,5};
}
static void video_span(void *surface,int x,int y,int width,unsigned rgb) {
    SDL_Renderer *r=surface;
    SDL_SetRenderDrawColor(r,rgb>>16,(rgb>>8)&255,rgb&255,255);
    SDL_RenderDrawLine(r,x,y,x+width-1,y);
}
static void render_video_hud(SDL_Renderer *r,int w,int h,int focus,bool paused,double clock,double duration) {
    struct media_rect rail=video_seek_rail(w,h),filled=rail;
    SDL_SetRenderDrawBlendMode(r,SDL_BLENDMODE_BLEND);
    for (int y=rail.y-27;y<h;++y) {
        int opacity=205*(y-rail.y+27)/(h-rail.y+27);
        SDL_SetRenderDrawColor(r,5,10,16,opacity);
        SDL_RenderDrawLine(r,0,y,w-1,y);
    }
    SDL_SetRenderDrawBlendMode(r,SDL_BLENDMODE_NONE);
    media_round_rect(r,video_span,rail,2,0x617083);
    if (duration>0) {
        double fraction=FFMAX(0.,FFMIN(1.,clock/duration));
        filled.w=(int)(rail.w*fraction);
        media_round_rect(r,video_span,filled,2,0x87ead8);
        struct media_rect knob={rail.x+filled.w-5,rail.y-2,10,9};
        media_round_rect(r,video_span,knob,4,0xe2fff8);
    }
    draw_media_controls(r,video_span,w,h,focus,paused,duration>0);
}
static int draw_video_picture(SDL_Renderer *r,SDL_Texture *texture,const SDL_Rect *dest,
                               bool hud,int w,int h,int focus,bool paused,double clock,double duration) {
    SDL_SetRenderDrawColor(r,0,0,0,255);
    if (SDL_RenderClear(r) || SDL_RenderCopy(r,texture,NULL,dest)) return -1;
    if (hud) render_video_hud(r,w,h,focus,paused,clock,duration);
    SDL_RenderPresent(r);
    return 0;
}
int main(int argc, char **argv) {
    if (argc!=4 && argc!=5) return 2;
    /* Pixi runs this player in its private X11 window. J36 still owns
     * direct-scanout composition and its d-pad media overlay. */
    const bool standalone=argc==5;
    int w=atoi(argv[2]),h=atoi(argv[3]);
    if(w<2||h<2||w>4096||h>4096||(standalone&&(w<160||h<120)))return 2;
    struct video_scanout *direct=open_scanout(w,h);
    struct video v={0};
    struct audio a={.fd=-1};
    v.file=avformat_alloc_context();
    if (!v.file) return 1;
    v.file->interrupt_callback=(AVIOInterruptCB){interrupted,&v};
    // FFmpeg's async protocol reads ahead on a bounded transport thread and
    // forwards seeks to the underlying file or HTTP range source.
    char buffered_input[PATH_MAX+32];
    const bool network=!strncmp(argv[1],"http://",7);
    const int length=snprintf(buffered_input,sizeof buffered_input,"async:%s%s",network?"":"file:",argv[1]);
    const char *input=length>=0 && (size_t)length<sizeof buffered_input && avio_find_protocol_name("async:") ?
        buffered_input : argv[1];
    if (avformat_open_input(&v.file,input,NULL,NULL)<0 || avformat_find_stream_info(v.file,NULL)<0) return fallback(argv);
    const AVCodec *decoder=NULL;
    int stream=av_find_best_stream(v.file,AVMEDIA_TYPE_VIDEO,-1,-1,&decoder,0);
    if (stream<0 || v.file->streams[stream]->disposition&AV_DISPOSITION_ATTACHED_PIC) return fallback(argv);
    v.track=v.file->streams[stream];
    v.codec=avcodec_alloc_context3(decoder);
    if(!v.codec || avcodec_parameters_to_context(v.codec,v.track->codecpar)<0) return fallback(argv);
    v.codec->thread_count=FFMIN(8,FFMAX(1,av_cpu_count()-1));v.codec->flags2|=AV_CODEC_FLAG2_FAST;
    AVRational rate=av_guess_frame_rate(v.file,v.track,NULL);
    if (v.codec->width>=1280 && rate.num>0 && av_q2d(rate)>35)
        v.codec->skip_frame=AVDISCARD_NONREF;
    v.codec->skip_loop_filter=AVDISCARD_ALL;
    if(avcodec_open2(v.codec,decoder,NULL)<0 || v.codec->width<1 || v.codec->height<1) return fallback(argv);
    v.origin=v.file->start_time!=AV_NOPTS_VALUE ? v.file->start_time/(double)AV_TIME_BASE : 0;
    v.duration=v.file->duration!=AV_NOPTS_VALUE ? v.file->duration/(double)AV_TIME_BASE : 0;
    AVRational sar=av_guess_sample_aspect_ratio(v.file,v.track,NULL);
    double aspect=(double)v.codec->width/v.codec->height * (sar.num>0 && sar.den>0?av_q2d(sar):1);
    v.width=w;v.height=(int)(w/aspect);
    if(v.height>h){v.height=h;v.width=(int)(h*aspect);}
    v.width=FFMAX(2,v.width&~1);v.height=FFMAX(2,v.height&~1);
    int audio=av_find_best_stream(v.file,AVMEDIA_TYPE_AUDIO,-1,-1,NULL,0);
    double audio_start=0;
    if(audio>=0 && v.file->streams[audio]->start_time!=AV_NOPTS_VALUE)
        audio_start=v.file->streams[audio]->start_time*av_q2d(v.file->streams[audio]->time_base)-v.origin;
    SDL_SetHint(SDL_HINT_FRAMEBUFFER_ACCELERATION,"0");
    if(SDL_Init(SDL_INIT_VIDEO|SDL_INIT_AUDIO|SDL_INIT_TIMER)<0) return fallback(argv);
    // Keep the launch animation visible until a complete frame is published.
    bool waiting_for_scanout=direct!=MAP_FAILED;
    SDL_Window *win=SDL_CreateWindow(standalone?argv[4]:"Diamond Video",0,0,w,h,
                                    SDL_WINDOW_BORDERLESS | (waiting_for_scanout ? SDL_WINDOW_HIDDEN : 0));
    if(!win || !(v.lock=SDL_CreateMutex()) || !(v.space=SDL_CreateCond())) return fallback(argv);
    SDL_Renderer *renderer=NULL;
    SDL_Texture *yuv=NULL,*rgb=NULL;
    SDL_Surface *surface=NULL;
    struct SwsContext *recovery_scaler=NULL;
    unsigned back=2;
    v.capacity=FRAME_CAPACITY;
    if (!standalone && direct==MAP_FAILED && getenv("DIAMOND_MEDIA_GL")) {
        renderer=SDL_CreateRenderer(win,-1,SDL_RENDERER_ACCELERATED);
        if (renderer) {
            yuv=SDL_CreateTexture(renderer,SDL_PIXELFORMAT_IYUV,SDL_TEXTUREACCESS_STREAMING,v.width,v.height);
            rgb=SDL_CreateTexture(renderer,SDL_PIXELFORMAT_ARGB8888,SDL_TEXTUREACCESS_STREAMING,v.width,v.height);
            if (!rgb || !yuv) {
                SDL_DestroyRenderer(renderer); renderer=NULL; yuv=NULL; rgb=NULL;
            } else {
                SDL_AtomicSet(&v.gpu_yuv,1);
                fprintf(stderr,"Media: using GL video presentation (%u queued frames)\n",v.capacity);
            }
        }
    }
    if (standalone && direct==MAP_FAILED && !renderer) {
        renderer=SDL_CreateRenderer(win,-1,SDL_RENDERER_SOFTWARE);
        if (!renderer) return fallback(argv);
        rgb=SDL_CreateTexture(renderer,SDL_PIXELFORMAT_ARGB8888,SDL_TEXTUREACCESS_STREAMING,v.width,v.height);
        if (!rgb) return fallback(argv);
    }
    bool seekable=v.duration>0 && v.file->pb && (v.file->pb->seekable&AVIO_SEEKABLE_NORMAL);
    int focus=PLAY_PAUSE, pressed=-2;
    bool have_texture=false, last_hud=false;
    Uint64 controls_until=SDL_GetTicks64()+4500;
    v.format=AV_PIX_FMT_BGRA;
    if (!renderer && direct==MAP_FAILED) {
        surface=SDL_GetWindowSurface(win);
        if (!surface || surface->format->BytesPerPixel!=4) return fallback(argv);
        if (surface->format->Rmask==0xff && surface->format->Bmask==0xff0000) v.format=AV_PIX_FMT_RGBA;
        else if(surface->format->Rmask!=0xff0000 || surface->format->Bmask!=0xff) return fallback(argv);
        SDL_FillRect(surface,NULL,0);
        SDL_UpdateWindowSurface(win);
    }
    SDL_Rect dest={(w-v.width)/2,(h-v.height)/2,v.width,v.height};
    if(audio>=0) {
        a.device=open_media_audio(2048);
        if(!a.device) {fprintf(stderr,"Audio output: %s\n",SDL_GetError());return 1;}
    }
    bool running=true,paused=false,rerun;
    int rc=0; double target=0;
    do {
        rerun=false; SDL_AtomicSet(&v.stop,0);SDL_AtomicSet(&v.eof,0);
        SDL_LockMutex(v.lock); v.clock=target;SDL_UnlockMutex(v.lock);
        if(target>0 || v.codec->frame_num) {
            int64_t ts=(int64_t)((target+v.origin)/av_q2d(v.track->time_base));
            if(av_seek_frame(v.file,stream,ts,AVSEEK_FLAG_BACKWARD)<0){rc=1;break;}
            avcodec_flush_buffers(v.codec);
        }
        uint64_t silence=audio_start>target ? (uint64_t)((audio_start-target)*DIAMOND_OUTPUT_RATE) : 0;
        if(a.device && !start_audio(&a,argv[1],target,audio)) {rc=1;break;}
        SDL_Thread *worker=SDL_CreateThread(decode_video,"video-decode",&v);
        if(!worker){rc=1;break;}
        uint64_t prev=SDL_GetPerformanceCounter(), buffer_start=SDL_GetTicks64();
        double elapsed=0,clock=target;
        bool audio_tail=false, buffered=false;
        unsigned presented=0;
        while(running && !rerun) {
            int error=SDL_AtomicGet(&v.read_error);
            if (error) {
                fprintf(stderr,"Media: reading input: %s\n",av_err2str(error));
                rc=1; running=false; break;
            }
            bool hud_dirty=false;
            SDL_Event e;
            while(SDL_PollEvent(&e)) {
                if(e.type==SDL_QUIT || (e.type==SDL_WINDOWEVENT && e.window.event==SDL_WINDOWEVENT_CLOSE)) running=false;
                if(e.type==SDL_WINDOWEVENT && e.window.event==SDL_WINDOWEVENT_FOCUS_LOST) pressed=-2;
                int action=-1;
                if (standalone && (e.type==SDL_MOUSEBUTTONDOWN || e.type==SDL_MOUSEBUTTONUP) &&
                    e.button.button==SDL_BUTTON_LEFT) {
                    int x=e.button.x,y=e.button.y;
                    int hit=media_action_at(media_controls_layout(w,h),x,y);
                    struct media_rect rail=video_seek_rail(w,h);
                    bool over_rail=seekable&&media_contains((struct media_rect){rail.x-10,rail.y-11,rail.w+20,27},x,y);
                    bool showing=paused || SDL_GetTicks64()<controls_until;
                    controls_until=SDL_GetTicks64()+4200; hud_dirty=true;
                    if (e.type==SDL_MOUSEBUTTONDOWN) pressed=showing?(over_rail?-3:hit):-2;
                    else {
                        if (pressed==-3) {
                            target=media_clamp_seek(x,rail.x,rail.w)/(double)rail.w*v.duration;
                            target=FFMIN(target,FFMAX(v.duration-.05,0));
                            rerun=true;
                        } else if (pressed>=0 && pressed==hit) action=focus=hit;
                        pressed=-2;
                    }
                } else if(e.type==SDL_KEYDOWN && !e.key.repeat) {
                    controls_until=SDL_GetTicks64()+4200; hud_dirty=true;
                    switch(e.key.keysym.sym) {
                    case SDLK_q:case SDLK_ESCAPE:action=CLOSE;break;
                    case SDLK_SPACE:case SDLK_p:action=PLAY_PAUSE;break;
                    case SDLK_LEFT:action=BACKWARD;break;
                    case SDLK_RIGHT:action=FORWARD;break;
                    case SDLK_TAB:case SDLK_DOWN:focus=(focus+1)%MEDIA_ACTIONS;break;
                    case SDLK_UP:focus=(focus+MEDIA_ACTIONS-1)%MEDIA_ACTIONS;break;
                    case SDLK_RETURN:if (standalone) action=focus;break;
                    }
                }
                switch (action) {
                case CLOSE:running=false;break;
                case PLAY_PAUSE:
                    paused=!paused;
                    if (paused && a.device && a.started) {
                        SDL_PauseAudioDevice(a.device,1);
                        a.started=false;
                    }
                    if (!paused) { buffered=false;buffer_start=SDL_GetTicks64(); }
                    break;
                case BACKWARD:case FORWARD:
                    if (!standalone || seekable) {
                        target=FFMAX(0,clock+(action==BACKWARD?-10:10));
                        if(v.duration>0)target=FFMIN(target,FFMAX(v.duration-.05,0));
                        rerun=true;
                    }
                    break;
                }
            }
            bool hud=standalone && (paused || SDL_GetTicks64()<controls_until);
            uint64_t now=SDL_GetPerformanceCounter();
            if(!paused && buffered)elapsed+=(now-prev)/(double)SDL_GetPerformanceFrequency();
            prev=now;
            if(!running || rerun) break;
            if (!buffered) {
                SDL_LockMutex(v.lock);
                buffered=v.count>=FFMIN(4u,v.capacity) || SDL_AtomicGet(&v.eof) || (v.count && SDL_GetTicks64()-buffer_start>=600);
                SDL_UnlockMutex(v.lock);
            }
            if(a.device && !audio_tail) {
                if(!pump_audio(&a,&silence,buffered && !paused)){rc=1;running=false;break;}
                uint64_t queued=SDL_GetQueuedAudioSize(a.device);
                clock=target+(a.bytes>=queued ? a.bytes-queued : 0)/
                    (double)(sizeof(int16_t)*DIAMOND_OUTPUT_CHANNELS*DIAMOND_OUTPUT_RATE);
                if(a.eof && !queued) {audio_tail=true;elapsed=clock-target;}
            } else clock=target+elapsed;
            if (paused) {
                if (standalone && renderer && have_texture && (hud_dirty || last_hud!=hud)) {
                    if (draw_video_picture(renderer,rgb,&dest,hud,w,h,focus,paused,clock,seekable?v.duration:0)) {
                        rc=1;running=false;break;
                    }
                    last_hud=hud;
                }
                SDL_Delay(8);continue;
            }
            SDL_LockMutex(v.lock);v.clock=clock;
            AVFrame *frame=NULL;
            while (v.count && (v.queue[v.head].pts<=clock+.012 || (!presented && !frame))) {
                av_frame_free(&frame);
                frame=v.queue[v.head].frame;
                v.queue[v.head].frame=NULL;
                v.head=(v.head+1)%FRAME_CAPACITY;
                v.count--;
            }
            bool empty=v.count==0;
            if(frame) SDL_CondSignal(v.space);
            SDL_UnlockMutex(v.lock);
            if(frame && direct!=MAP_FAILED) {
                uint8_t *out=video_slot(direct,back,(size_t)w*h*4)+((size_t)dest.y*w+dest.x)*4;
                for(int y=0;y<dest.h;y++) memcpy(out+(size_t)y*w*4,frame->data[0]+y*frame->linesize[0],dest.w*4);
                back=video_publish(direct,back);
                if (waiting_for_scanout) {
                    SDL_ShowWindow(win);
                    waiting_for_scanout=false;
                }
                av_frame_free(&frame);presented++;
            }
            if(frame) {
                if (renderer) {
                    SDL_Texture *texture=rgb;
                    int uploaded;
                    if (frame->format==AV_PIX_FMT_YUV420P) {
                        texture=yuv;
                        SDL_SetYUVConversionMode(frame->color_range==AVCOL_RANGE_JPEG ? SDL_YUV_CONVERSION_JPEG :
                            frame->colorspace==AVCOL_SPC_BT709 ? SDL_YUV_CONVERSION_BT709 : SDL_YUV_CONVERSION_BT601);
                        uploaded=SDL_UpdateYUVTexture(yuv,NULL,frame->data[0],frame->linesize[0],
                            frame->data[1],frame->linesize[1],frame->data[2],frame->linesize[2]);
                    } else uploaded=SDL_UpdateTexture(rgb,NULL,frame->data[0],frame->linesize[0]);
                    if (!uploaded && !draw_video_picture(renderer,texture,&dest,hud,w,h,focus,paused,clock,seekable?v.duration:0)) {
                        have_texture=true; last_hud=hud;
                        av_frame_free(&frame); presented++;
                    } else {
                        if (standalone) { av_frame_free(&frame); rc=1; running=false; break; }
                        SDL_AtomicSet(&v.gpu_yuv,0);
                        SDL_DestroyRenderer(renderer); renderer=NULL;
                        surface=SDL_GetWindowSurface(win);
                        if (!surface || surface->format->format!=SDL_PIXELFORMAT_RGB888) {
                            av_frame_free(&frame); rc=1; running=false; break;
                        }
                        SDL_FillRect(surface,NULL,0);
                        SDL_UpdateWindowSurface(win);
                    }
                }
            }
            if(frame) {
                if (SDL_LockSurface(surface)<0) { av_frame_free(&frame);rc=1;running=false;break; }
                Uint8 *row=(Uint8*)surface->pixels+dest.y*surface->pitch+dest.x*4;
                if (frame->format==AV_PIX_FMT_YUV420P) {
                    // Frames already queued when GL failed still own decoder planes.
                    recovery_scaler=sws_getCachedContext(recovery_scaler,frame->width,frame->height,frame->format,
                        dest.w,dest.h,AV_PIX_FMT_BGRA,SWS_FAST_BILINEAR,NULL,NULL,NULL);
                    uint8_t *out[4]={row}; int pitch[4]={surface->pitch};
                    if (!recovery_scaler || sws_scale(recovery_scaler,(const uint8_t *const*)frame->data,
                        frame->linesize,0,frame->height,out,pitch)<=0) {rc=1;running=false;}
                } else {
                    for(int y=0;y<dest.h;y++,row+=surface->pitch)
                        memcpy(row,frame->data[0]+y*frame->linesize[0],dest.w*4);
                }
                SDL_UnlockSurface(surface);
                if (SDL_UpdateWindowSurfaceRects(win,&dest,1)<0) {rc=1;running=false;}
                av_frame_free(&frame);presented++;
            }
            if (standalone && renderer && have_texture && last_hud!=hud) {
                if (draw_video_picture(renderer,rgb,&dest,hud,w,h,focus,paused,clock,seekable?v.duration:0)) {
                    rc=1;running=false;break;
                }
                last_hud=hud;
            }
            if((!a.device||audio_tail) && ((SDL_AtomicGet(&v.eof)&&empty) ||
                (v.duration>0 && clock>=v.duration+.1)))running=false;
            SDL_Delay(4);
        }
        SDL_LockMutex(v.lock);SDL_AtomicSet(&v.stop,1);SDL_CondBroadcast(v.space);SDL_UnlockMutex(v.lock);
        stop_audio(&a);SDL_WaitThread(worker,NULL);
        for(unsigned i=0;i<FRAME_CAPACITY;i++) av_frame_free(&v.queue[i].frame);
        v.head=v.count=0;
        fprintf(stderr,"Media: displayed %u frames, playback clock %.3f s\n",presented,clock);
    }while(running && rerun);
    stop_audio(&a);if(a.device)SDL_CloseAudioDevice(a.device);
    if(direct!=MAP_FAILED) munmap(direct,video_mapping_size(w,h));
    if(renderer) SDL_DestroyRenderer(renderer);
    sws_freeContext(recovery_scaler);
    sws_freeContext(v.scaler);avcodec_free_context(&v.codec);avformat_close_input(&v.file);
    SDL_DestroyCond(v.space);SDL_DestroyMutex(v.lock);SDL_DestroyWindow(win);SDL_Quit();
    return rc;
}
