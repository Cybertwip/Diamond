"""The actual shared SDL/framebuffer painter is also usable without a display."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which("cc"), "C compiler not available")
class MediaControlsTest(unittest.TestCase):
    def test_layout_hit_targets_and_paint_geometry(self):
        includes = Path(__file__).resolve().parents[1] / "tools"
        program = r'''
#include <assert.h>
#include "media-controls.h"

static int width,height,calls;
static void span(void *target,int x,int y,int n,unsigned rgb) {
    (void)target;
    assert(x>=0 && y>=0 && y<height && n>0 && x+n<=width && rgb<=0xffffff);
    ++calls;
}

int main(void) {
    const int sizes[][2]={{320,200},{480,320},{640,480},{1024,566},{600,1024},{136,116}};
    assert(BACKWARD==0 && PLAY_PAUSE==1 && FORWARD==2 && CLOSE==3);
    for (unsigned n=0;n<sizeof sizes/sizeof *sizes;++n) {
        width=sizes[n][0];height=sizes[n][1];
        struct media_controls c=media_controls_layout(width,height);
        assert(c.panel.w && c.panel.h);
        for (int i=0;i<MEDIA_ACTIONS;++i) {
            struct media_rect b=c.buttons[i];
            assert(b.x>0 && b.y>0 && b.x+b.w<width && b.y+b.h<height);
            assert(media_action_at(c,b.x+b.w/2,b.y+b.h/2)==i);
            if (i+1<MEDIA_ACTIONS) {
                assert(b.x+b.w<c.buttons[i+1].x);
                assert(media_action_at(c,b.x+b.w,b.y+b.h/2)==-1);
            }
        }
        calls=0;
        draw_media_controls(0,span,width,height,PLAY_PAUSE,true,true);
        assert(calls>100);
        draw_media_controls(0,span,width,height,CLOSE,false,false);
        assert(calls>200);
    }
    assert(!media_controls_layout(120,80).panel.w);
    assert(media_action_at(media_controls_layout(120,80),3,3)==-1);
    assert(media_clamp_seek(-100,10,70)==0);
    assert(media_clamp_seek(48,10,70)==38);
    assert(media_clamp_seek(180,10,70)==70);
    assert(media_symbol(PLAY_PAUSE,0,0,true));
    assert(!media_symbol(PLAY_PAUSE,0,0,false));
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "controls"
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", str(includes),
                 "-x", "c", "-", "-o", str(binary)],
                input=program, text=True, check=True,
            )
            subprocess.run([str(binary)], check=True)


if __name__ == "__main__":
    unittest.main()
