// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include "audio-output.h"
#include <SDL.h>
#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libswscale/swscale.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <unistd.h>

struct video {
    AVFormatContext *file;
    AVCodecContext *codec;
    AVStream *track;
    struct SwsContext *scaler;
    double origin, duration, clock, pending_pts;
    SDL_mutex *lock;
    SDL_atomic_t stop, eof;
    AVFrame *pending;
    int width,height;
};

static int interrupted(void *v) {return SDL_AtomicGet(&((struct video*)v)->stop);}
static double reference(struct video *v) {
    SDL_LockMutex(v->lock); double sec=v->clock; SDL_UnlockMutex(v->lock); return sec;
}

static int decode_video(void *opaque) {
    struct video *v=opaque;
    // Leave the audio decoder and device callbacks runnable under heavy H.264 load.
    errno=0;
    if (nice(3)==-1 && errno) perror("Video decoder priority");
    AVPacket *pkt=av_packet_alloc();
    AVFrame *in=av_frame_alloc(),*screen=av_frame_alloc();
    if (!pkt || !in || !screen) goto done;
    screen->format=AV_PIX_FMT_YUV420P;screen->width=v->width;screen->height=v->height;
    if (av_frame_get_buffer(screen,32)<0) goto done;
    bool drain=false, need_packet=true;
    double last=-10, next_jump=0;
    while (!interrupted(v)) {
        int rc=avcodec_receive_frame(v->codec,in);
        if (rc==AVERROR(EAGAIN)) {
            if (drain) break;
            if (need_packet) {
                do {
                    av_packet_unref(pkt);
                    rc=av_read_frame(v->file,pkt);
                } while (rc>=0 && pkt->stream_index!=v->track->index && !interrupted(v));
                if (rc<0) { avcodec_send_packet(v->codec,NULL); drain=true; continue; }
            }
            rc=avcodec_send_packet(v->codec,pkt);
            need_packet=rc!=AVERROR(EAGAIN);
            continue;
        }
        if (rc<0) break;
        double pts=in->best_effort_timestamp==AV_NOPTS_VALUE ? last+1./30 :
            in->best_effort_timestamp*av_q2d(v->track->time_base)-v->origin;
        double clock=reference(v);
        // Never hold up audio behind a full video packet queue. When decode
        // falls behind, resume at a nearby independently decodable picture.
        if (clock-pts>.28 && clock>=next_jump) {
            int64_t ts=(int64_t)((v->origin+clock)/av_q2d(v->track->time_base));
            int index=av_index_search_timestamp(v->track,ts,AVSEEK_FLAG_BACKWARD);
            const AVIndexEntry *key=index>=0 ? avformat_index_get_entry(v->track,index) : NULL;
            if (key && (key->flags & AVINDEX_KEYFRAME) && key->timestamp<=ts &&
                key->timestamp*av_q2d(v->track->time_base)-v->origin>pts+.15) {
                int64_t target=key->timestamp;
                if (av_seek_frame(v->file,v->track->index,target,AVSEEK_FLAG_BACKWARD)>=0) {
                    avcodec_flush_buffers(v->codec);av_packet_unref(pkt);need_packet=true;
                    next_jump=clock+.35; continue;
                }
            }
            next_jump=clock+.2;
        }
        // Converting pictures between 30 Hz presentation slots consumes time
        // needed for reference-frame decode on a 60 Hz source.
        if (pts-last<1./30-.002 && pts>=last) continue;
        while (!interrupted(v) && pts>reference(v)+.04) SDL_Delay(5);
        if (interrupted(v)) break;
        v->scaler=sws_getCachedContext(v->scaler,in->width,in->height,in->format,
            v->width,v->height,AV_PIX_FMT_YUV420P,SWS_FAST_BILINEAR,NULL,NULL,NULL);
        if (!v->scaler || av_frame_make_writable(screen)<0) break;
        sws_scale(v->scaler,(const uint8_t*const*)in->data,in->linesize,0,in->height,screen->data,screen->linesize);
        AVFrame *next=av_frame_clone(screen);
        if (!next) break;
        SDL_LockMutex(v->lock);
        while (v->pending && v->pending_pts >= v->clock-.035 && !interrupted(v)) {
            SDL_UnlockMutex(v->lock);
            SDL_Delay(2);
            SDL_LockMutex(v->lock);
        }
        av_frame_free(&v->pending);v->pending=next;v->pending_pts=pts;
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
static bool pump_audio(struct audio *a, uint64_t *silence) {
    unsigned char buf[16384];
    const unsigned frame_bytes=sizeof(int16_t)*MIXOS_OUTPUT_CHANNELS;
    while (!a->eof && SDL_GetQueuedAudioSize(a->device)<MIXOS_OUTPUT_RATE*frame_bytes/2) {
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
    if (!a->started && (a->eof || a->bytes>=MIXOS_OUTPUT_RATE*frame_bytes/5)) {
        SDL_PauseAudioDevice(a->device,0);a->started=true;
    }
    return true;
}

static int fallback(char **argv) {
    execl("/usr/bin/ffplay","ffplay","-noborder","-left","0","-top","0","-x",argv[2],"-y",argv[3],
          "-sync","audio","-framedrop","-threads","3","-af","aresample=48000,aformat=channel_layouts=stereo,volume=6dB,alimiter=limit=0.96:level=0",
          "-loglevel","warning","-autoexit",argv[1],(char *)NULL);
    perror("Media player"); return 127;
}
int main(int argc, char **argv) {
    if (argc!=4) return 2;
    int w=atoi(argv[2]),h=atoi(argv[3]);
    if(w<2||h<2||w>4096||h>4096)return 2;
    struct video v={0};
    struct audio a={.fd=-1};
    v.file=avformat_alloc_context();
    if (!v.file) return 1;
    v.file->interrupt_callback=(AVIOInterruptCB){interrupted,&v};
    if (avformat_open_input(&v.file,argv[1],NULL,NULL)<0 || avformat_find_stream_info(v.file,NULL)<0) return fallback(argv);
    const AVCodec *decoder=NULL;
    int stream=av_find_best_stream(v.file,AVMEDIA_TYPE_VIDEO,-1,-1,&decoder,0);
    if (stream<0 || v.file->streams[stream]->disposition&AV_DISPOSITION_ATTACHED_PIC) return fallback(argv);
    v.track=v.file->streams[stream];
    v.codec=avcodec_alloc_context3(decoder);
    if(!v.codec || avcodec_parameters_to_context(v.codec,v.track->codecpar)<0) return fallback(argv);
    v.codec->thread_count=3;v.codec->flags2|=AV_CODEC_FLAG2_FAST;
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
    if(SDL_Init(SDL_INIT_VIDEO|SDL_INIT_AUDIO|SDL_INIT_TIMER)<0) return fallback(argv);
    SDL_Window *win=SDL_CreateWindow("MixOS Video",0,0,w,h,SDL_WINDOW_BORDERLESS);
    SDL_Renderer *r=win?SDL_CreateRenderer(win,-1,SDL_RENDERER_SOFTWARE):NULL;
    SDL_Texture *tex=r?SDL_CreateTexture(r,SDL_PIXELFORMAT_IYUV,SDL_TEXTUREACCESS_STREAMING,v.width,v.height):NULL;
    if(!tex || !(v.lock=SDL_CreateMutex())) return fallback(argv);
    if(audio>=0) {
        SDL_AudioSpec want={.freq=MIXOS_OUTPUT_RATE,.format=AUDIO_S16SYS,.channels=MIXOS_OUTPUT_CHANNELS,.samples=2048};
        a.device=SDL_OpenAudioDevice(NULL,0,&want,NULL,0);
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
        uint64_t silence=audio_start>target ? (uint64_t)((audio_start-target)*MIXOS_OUTPUT_RATE) : 0;
        if(a.device && !start_audio(&a,argv[1],target,audio)) {rc=1;break;}
        SDL_Thread *worker=SDL_CreateThread(decode_video,"video-decode",&v);
        if(!worker){rc=1;break;}
        uint64_t prev=SDL_GetPerformanceCounter();
        double elapsed=0,clock=target;
        bool audio_tail=false;
        unsigned presented=0;
        while(running && !rerun) {
            SDL_Event e;
            while(SDL_PollEvent(&e)) {
                if(e.type==SDL_QUIT) running=false;
                if(e.type!=SDL_KEYDOWN||e.key.repeat)continue;
                switch(e.key.keysym.sym) {
                case SDLK_q:case SDLK_ESCAPE:running=false;break;
                case SDLK_SPACE:case SDLK_p:paused=!paused;if(a.device&&a.started)SDL_PauseAudioDevice(a.device,paused);break;
                case SDLK_LEFT:case SDLK_RIGHT:
                    target=FFMAX(0,clock+(e.key.keysym.sym==SDLK_LEFT?-10:10));
                    if(v.duration>0)target=FFMIN(target,FFMAX(v.duration-.05,0));
                    rerun=true;break;
                }
            }
            uint64_t now=SDL_GetPerformanceCounter();
            if(!paused)elapsed+=(now-prev)/(double)SDL_GetPerformanceFrequency();
            prev=now;
            if(paused || !running || rerun){SDL_Delay(8);continue;}
            if(a.device && !audio_tail) {
                if(!pump_audio(&a,&silence)){rc=1;running=false;break;}
                uint64_t queued=SDL_GetQueuedAudioSize(a.device);
                clock=target+(a.bytes>=queued ? a.bytes-queued : 0)/
                    (double)(sizeof(int16_t)*MIXOS_OUTPUT_CHANNELS*MIXOS_OUTPUT_RATE);
                if(a.eof && !queued) {audio_tail=true;elapsed=clock-target;}
            } else clock=target+elapsed;
            SDL_LockMutex(v.lock);v.clock=clock;
            AVFrame *frame=NULL;
            if(v.pending && (presented==0 || v.pending_pts<=clock+.018)) {frame=v.pending;v.pending=NULL;}
            bool empty=!v.pending;
            SDL_UnlockMutex(v.lock);
            if(frame) {
                SDL_UpdateYUVTexture(tex,NULL,frame->data[0],frame->linesize[0],frame->data[1],frame->linesize[1],frame->data[2],frame->linesize[2]);
                SDL_Rect dest={(w-v.width)/2,(h-v.height)/2,v.width,v.height};
                SDL_RenderClear(r);SDL_RenderCopy(r,tex,NULL,&dest);SDL_RenderPresent(r);
                av_frame_free(&frame);presented++;
            }
            if((!a.device||audio_tail) && ((SDL_AtomicGet(&v.eof)&&empty) ||
                (v.duration>0 && clock>=v.duration+.1)))running=false;
            SDL_Delay(4);
        }
        SDL_AtomicSet(&v.stop,1);stop_audio(&a);SDL_WaitThread(worker,NULL);av_frame_free(&v.pending);
        fprintf(stderr,"Media: displayed %u frames, playback clock %.3f s\n",presented,clock);
    }while(running && rerun);
    stop_audio(&a);if(a.device)SDL_CloseAudioDevice(a.device);
    sws_freeContext(v.scaler);avcodec_free_context(&v.codec);avformat_close_input(&v.file);
    SDL_DestroyMutex(v.lock);SDL_DestroyTexture(tex);SDL_DestroyRenderer(r);SDL_DestroyWindow(win);SDL_Quit();
    return rc;
}
