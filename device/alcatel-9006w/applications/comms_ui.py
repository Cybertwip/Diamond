# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Diamond communications design system. Tk only; no extra runtime dependencies.
All drawing and gestures are local UI work; device requests remain in Window.
"""
import tkinter as tk
import time
from tkinter import font as tkfont
from touchui import Window

BG = '#101722'
CARD = '#192433'
PANEL = '#243244'
SELECTED = '#304a64'
FG = '#f1f5fb'
MUTED = '#9fadc1'
ACCENT = '#83e0c9'
BORDER = '#304055'
POSITIVE = '#62e4b0'
DANGER = '#883f53'
ALICE = '#c5b5ff'
AVATARS = ('#394a78', '#4b4071', '#235a58', '#6c4157', '#744b36')
ALICE_SURFACE = '#40375c'
STATUS_SURFACE = '#182e35'


def face(px, bold=False):
    return ('DejaVu Sans', -px, 'bold' if bold else 'normal')


def rounded(c, x, y, w, h, r, fill, outline='', tag='art'):
    if w <= 0 or h <= 0:
        return
    r = min(r, w/2, h/2)
    pts = [x+r,y,x+w-r,y,x+w,y,x+w,y+r,x+w,y+h-r,x+w,y+h,x+w-r,y+h,
           x+r,y+h,x,y+h,x,y+h-r,x,y+r,x,y,x+r,y]
    c.create_polygon(*pts, smooth=True, splinesteps=12, fill=fill, outline=outline, tags=tag)


def icon(c, name, x, y, size=20, color=FG, tag='art'):
    """Draw small scalable symbols, not glyphs from an optional icon font."""
    s = size/24
    def pt(a,b): return x+a*s,y+b*s
    def coords(p): return [q for i in range(0,len(p),2) for q in pt(p[i],p[i+1])]
    def line(*p, smooth=False):
        c.create_line(*coords(p), fill=color, width=max(1,1.85*s), capstyle='round', joinstyle='round', smooth=smooth, tags=tag)
    def oval(a,b,d,e,fill=''):
        c.create_oval(*pt(a,b),*pt(d,e),outline=color,fill=fill,width=max(1,1.7*s),tags=tag)
    def rect(a,b,d,e):
        c.create_rectangle(*pt(a,b),*pt(d,e),outline=color,width=max(1,1.7*s),tags=tag)
    if name in ('call','end'):
        # Recognizable bent handset, not a font-dependent emoji.
        points=[4,3,8,2,11,8,8,11,13,16,16,13,22,16,21,21,16,22,9,18,4,13,2,7]
        if name=='end':
            points=[2,11,5,8,10,6,14,6,19,8,22,11,22,16,17,16,15,12,9,12,7,16,2,16]
        c.create_polygon(*coords(points),fill=color,smooth=True,splinesteps=12,tags=tag)
    elif name=='keypad':
        for a in (5,12,19):
            for b in (5,12,19):
                oval(a-1.5,b-1.5,a+1.5,b+1.5,color)
    elif name=='contacts':
        oval(8,3,16,11); line(3,21,3,18,6,14,18,14,21,18,21,21,smooth=True)
    elif name=='message':
        line(3,4,21,4,21,17,10,17,5,21,5,17,3,17,3,4);line(7,9,17,9);line(7,13,14,13)
    elif name=='sim':
        line(5,2,15,2,20,7,20,22,5,22,5,2);rect(9,10,16,18);line(9,14,16,14);line(12,10,12,18)
    elif name=='send':
        line(2,3,22,12,2,21,6,12,2,3);line(6,12,22,12)
    elif name=='reply':
        line(10,4,3,11,10,18);line(3,11,15,11,20,14,21,20,smooth=True)
    elif name=='new':
        line(12,3,12,21);line(3,12,21,12)
    elif name=='backspace':
        line(9,4,22,4,22,20,9,20,2,12,9,4);line(12,8,18,16);line(18,8,12,16)
    elif name=='left': line(15,4,7,12,15,20)
    elif name=='right': line(9,4,17,12,9,20)
    elif name=='close': line(5,5,19,19);line(19,5,5,19)
    elif name=='inbox':
        line(4,5,20,5,23,13,23,21,1,21,1,13,4,5);line(1,13,8,13,9,16,15,16,16,13,23,13)
    elif name=='refresh':
        line(20,8,18,4,12,2,6,4,3,10,4,17,10,21,17,20,21,15,smooth=True);line(20,3,20,9,14,9)
    elif name=='check': line(4,12,9,17,20,6)
    elif name=='sd':
        line(5,2,15,2,20,7,20,22,5,22,5,2);line(9,4,9,9);line(12,4,12,9);line(15,5,15,9)
    elif name=='signal':
        for i in range(4):
            a=3+i*5; line(a,21,a,17-i*4)
    elif name=='info':
        oval(2,2,22,22);line(12,11,12,17);oval(11.5,6,12.5,7,color)
    else:
        oval(5,5,19,19)


def initials(name):
    parts = str(name or '').strip().split()
    if not parts or not any(c.isalpha() for c in ''.join(parts)):
        return ''
    return ''.join(p[0].upper() for p in parts[:2])[:2]


def short(value, n=80):
    value = ' '.join(str(value or '').split())
    return value if len(value)<=n else value[:n-1]+'…'


def fit(value, f, width):
    value=short(value,256)
    if f.measure(value)<=width:
        return value
    lo,hi=0,len(value)
    while lo<hi:
        mid=(lo+hi+1)//2
        if f.measure(value[:mid]+'…')<=width: lo=mid
        else: hi=mid-1
    return value[:lo]+'…' if width>=f.measure('…') else ''


def timestamp(value):
    # Retain the source timezone; do not infer a valid device clock.
    value=str(value or '')
    if len(value)>=16 and value[4:5]=='-' and value[10:11] in ('T',' '):
        return value[:10]+'  '+value[11:16]
    return short(value,28)


class Action(tk.Canvas):
    """Icon-labelled touch target; pointer activation occurs on release only."""
    def __init__(self,parent,text,command,*,glyph=None,tone='normal',height=42,width=None,
                 secondary='',font_px=14,selected=False,radius=14,accent=ACCENT,**kwargs):
        self.accent=accent
        self.title,self.command,self.glyph=text,command,glyph
        self.tone,self.secondary,self.font_px,self.selected=tone,secondary,font_px,selected
        self.radius=radius
        self.enabled=True; self.pressed=False; self.press_origin=None
        self.main_font=tkfont.Font(root=parent,font=face(font_px,True))
        self.sub_font=tkfont.Font(root=parent,font=face(10))
        width=width or max(46,self.main_font.measure(text)+(30 if glyph else 0)+26)
        super().__init__(parent,width=width,height=height,bg=parent.cget('bg'),highlightthickness=0,bd=0,takefocus=1,**kwargs)
        self.bind('<Configure>',self.paint);self.bind('<FocusIn>',self.paint);self.bind('<FocusOut>',self._cancel_press)
        self.bind('<Leave>',self._cancel_press);self.bind('<Unmap>',self._cancel_press)
        self.bind('<ButtonPress-1>',self._press);self.bind('<B1-Motion>',self._move);self.bind('<ButtonRelease-1>',self._release)
        self.bind('<Return>',self._key);self.bind('<space>',self._key)
        self.after_idle(self.paint)

    def _cancel_press(self,_event=None):
        self.pressed=False;self.press_origin=None;self.paint()

    def _press(self,event):
        if self.enabled:
            self.press_origin=(event.x,event.y);self.pressed=True;self.paint()

    def _move(self,event):
        if self.press_origin is not None:
            x,y=self.press_origin
            if max(abs(event.x-x),abs(event.y-y))>12:
                self._cancel_press()

    def _release(self,event):
        origin=self.press_origin
        fire=(self.pressed and self.enabled and origin is not None and
              max(abs(event.x-origin[0]),abs(event.y-origin[1]))<=12 and
              0<=event.x<self.winfo_width() and 0<=event.y<self.winfo_height())
        self._cancel_press()
        if fire:self.command()

    def _key(self,_event):
        self._cancel_press()
        if self.enabled:self.command()
        return 'break'

    def set_selected(self,value):
        if self.selected!=bool(value): self.selected=bool(value);self.paint()

    def configure(self,cnf=None,**kw):
        if cnf is not None:
            if not isinstance(cnf,dict):return super().configure(cnf,**kw)
            kw={**cnf,**kw}
        if not kw:return super().configure()
        if 'text' in kw:self.title=kw.pop('text')
        if 'state' in kw:
            self.enabled=kw.pop('state')!='disabled'
            if not self.enabled:self.pressed=False;self.press_origin=None
        if kw:super().configure(**kw)
        self.paint()
    config=configure

    def cget(self,key):
        if key=='text':return self.title
        if key=='state':return 'normal' if self.enabled else 'disabled'
        return super().cget(key)

    def paint(self,_event=None):
        if not self.winfo_exists():return
        self.delete('art');w,h=self.winfo_width(),self.winfo_height()
        if w<3 or h<3:return
        active = ALICE_SURFACE if self.accent == ALICE else STATUS_SURFACE
        fill = {'positive': POSITIVE, 'danger': DANGER, 'primary': self.accent,
                'quiet': CARD}.get(self.tone, PANEL)
        if self.selected:
            fill = active
        color = self.accent if self.selected else FG
        if fill in (POSITIVE, self.accent):
            color = BG
        if not self.enabled:
            fill, color = CARD, '#8899b0'
        # Reserve an inset, then enlarge only the drawn button on touch.
        # Widget size, layout and activation region never change.
        inset_x=min(5,max(2,round(w*.02)));inset_y=min(3,max(2,round(h*.02)))
        touched=self.enabled and self.pressed
        dx=1 if touched else inset_x;dy=1 if touched else inset_y
        rounded(self,dx,dy,w-2*dx,h-2*dy,min(self.radius,(h-2*dy)/2),fill)
        if self.enabled and (self.selected or self.focus_get() is self):
            mark = color if fill in (POSITIVE, self.accent) else self.accent
            self.create_line(w*.40, h-dy-4, w*.60, h-dy-4, fill=mark,
                             width=2, capstyle='round', tags='art')
        factor=1.04 if touched else 1.0
        self.main_font.configure(size=-max(1,round(self.font_px*factor)))
        self.sub_font.configure(size=-max(1,round(10*factor)))
        if self.secondary:
            self.create_text(w/2,h*(.37 if self.secondary.strip() else .5),text=self.title,fill=color,font=self.main_font,tags='art')
            self.create_text(w/2,h*.75,text=' '.join(self.secondary),fill=self.accent if self.enabled else MUTED,font=self.sub_font,tags='art')
        else:
            glyphsize=round(19*factor) if self.glyph else 0
            text=fit(self.title,self.main_font,max(0,w-20-glyphsize-(7 if self.glyph and self.title else 0)))
            tw=self.main_font.measure(text);total=tw+glyphsize+(7 if glyphsize and text else 0)
            left=(w-total)/2
            if self.glyph:icon(self,self.glyph,left,(h-glyphsize)/2,glyphsize,color)
            if text:self.create_text(left+glyphsize+(7 if glyphsize else 0),h/2,text=text,anchor='w',fill=color,font=self.main_font,tags='art')


class CardList(tk.Canvas):
    """Bounded touch-scroll card list, with stable selection across polling."""
    def __init__(self,parent,*,empty='Nothing here yet',row_height=64,on_select=None,activate_on_step=True,accent=ACCENT):
        self.accent=accent
        super().__init__(parent,bg=parent.cget('bg'),bd=0,highlightthickness=0,height=120,takefocus=1)
        self.rows=[];self.selected=None;self.empty=empty;self.row_height=row_height;self.on_select=on_select
        self.press=None;self.pressed_id=None
        self.activate_on_step=activate_on_step
        self.title_font=tkfont.Font(root=parent,font=face(15,True));self.meta_font=tkfont.Font(root=parent,font=face(11));self.sub_font=tkfont.Font(root=parent,font=face(13))
        self.bind('<Configure>',lambda e:self.paint());self.bind('<ButtonPress-1>',self._down);self.bind('<B1-Motion>',self._move);self.bind('<ButtonRelease-1>',self._up)
        self.bind('<Leave>',self._cancel_press);self.bind('<Unmap>',self._cancel_press);self.bind('<FocusOut>',self._cancel_press)
        self.bind('<MouseWheel>',lambda e:self.yview_scroll(-1 if e.delta>0 else 1,'units'))
        self.bind('<Button-4>',lambda e:self.yview_scroll(-1,'units'));self.bind('<Button-5>',lambda e:self.yview_scroll(1,'units'))
        self.bind('<Up>',lambda e:self._step(-1));self.bind('<Down>',lambda e:self._step(1));self.bind('<Return>',lambda e:self._notify())
        self.configure(yscrollincrement=16)

    def set_rows(self,rows):
        rows=list(rows)
        if rows==self.rows:return
        old=self.yview()[0] if self.rows else 0
        self.press=None;self.pressed_id=None
        self.rows=rows
        if self.selected not in {r['id'] for r in rows}:self.selected=None
        self.paint();self.yview_moveto(old)

    def curselection(self):
        return tuple(i for i,row in enumerate(self.rows) if row['id']==self.selected)

    def selection_set(self,index):
        if 0<=index<len(self.rows):self.selected=self.rows[index]['id'];self.paint()

    def _notify(self):
        if self.on_select:self.on_select()

    def _step(self,step):
        if self.rows:
            i=self.curselection();index=max(0,min(len(self.rows)-1,(i[0]+step) if i else 0))
            self.selection_set(index)
            top=self.canvasy(0);bottom=top+self.winfo_height(); y=index*self.row_height
            total=max(self.winfo_height(),len(self.rows)*self.row_height)
            if y<top:self.yview_moveto(y/total)
            elif y+self.row_height>bottom:self.yview_moveto((y+self.row_height-self.winfo_height())/total)
            if self.activate_on_step:self._notify()
        return 'break'

    def _cancel_press(self,_event=None):
        if self.press is not None or self.pressed_id is not None:
            self.press=None;self.pressed_id=None;self.paint()

    def _down(self,event):
        self.focus_set();self.press=[event.x,event.y,self.canvasy(0),False]
        index=int(self.canvasy(event.y)//self.row_height)
        self.pressed_id=self.rows[index]['id'] if 0<=index<len(self.rows) else None
        self.paint()

    def _move(self,event):
        if not self.press:return
        x,y,top,drag=self.press
        if abs(event.y-y)>9 or abs(event.x-x)>9:
            self.press[3]=True
            if self.pressed_id is not None:self.pressed_id=None;self.paint()
        total=len(self.rows)*self.row_height
        if self.press[3] and total>self.winfo_height() and abs(event.y-y)>abs(event.x-x):
            self.yview_moveto(max(0,top+y-event.y)/total)

    def _up(self,event):
        press,pressed_id=self.press,self.pressed_id
        self._cancel_press()
        if not press or press[3] or abs(event.y-press[1])>9 or abs(event.x-press[0])>9:return
        if 0<=event.x<self.winfo_width() and 0<=event.y<self.winfo_height():
            index=int(self.canvasy(event.y)//self.row_height)
            if 0<=index<len(self.rows) and self.rows[index]['id']==pressed_id:self.selection_set(index);self._notify()

    def paint(self):
        self.delete('art');w,h=self.winfo_width(),self.winfo_height()
        if w<10:return
        self.configure(scrollregion=(0,0,w,max(h,len(self.rows)*self.row_height)))
        if not self.rows:
            icon(self,'message',w/2-15, max(8,h/2-36),30,MUTED)
            self.create_text(w/2,max(43,h/2+13),text=self.empty,width=max(10,w-22),justify='center',fill=MUTED,font=self.sub_font,tags='art');return
        for i,row in enumerate(self.rows):
            y=i*self.row_height;selected=row['id']==self.selected
            touched=row['id']==self.pressed_id
            dx=1 if touched else 5;dy=1 if touched else 3
            active = ALICE_SURFACE if self.accent == ALICE else SELECTED
            rounded(self,dx,y+dy,w-2*dx,self.row_height-2*dy,13,active if selected else PANEL)
            a=36;cx=15+a/2;cy=y+self.row_height/2
            avatar=initials(row.get('avatar',row.get('title')))
            background = AVATARS[sum(map(ord, avatar)) % len(AVATARS)]
            self.create_oval(cx-a/2,cy-a/2,cx+a/2,cy+a/2,fill=background,
                             outline=self.accent if selected else '',tags='art')
            if avatar:self.create_text(cx,cy,text=avatar,font=self.title_font,fill=FG,tags='art')
            else:icon(self,row.get('icon','contacts'),cx-10,cy-10,20,FG)
            tx=62;meta=fit(row.get('meta',''),self.meta_font,max(0,w//3))
            mw=self.meta_font.measure(meta);right=w-13-(10 if row.get('unread') else 0)
            self.create_text(tx,y+19,text=fit(row.get('title',''),self.title_font,right-tx-mw-8),anchor='w',font=self.title_font,fill=FG,tags='art')
            if meta:self.create_text(right,y+19,text=meta,anchor='e',font=self.meta_font,fill=MUTED,tags='art')
            self.create_text(tx,y+41,text=fit(row.get('subtitle',''),self.sub_font,w-tx-16),anchor='w',font=self.sub_font,fill=MUTED,tags='art')
            if row.get('unread'):self.create_oval(w-17,y+14,w-10,y+21,fill=self.accent,outline='',tags='art')


ICONS={'Contacts':'contacts','New':'new','New message':'new','Reply':'reply','More text':'right','Call':'call','Answer':'call','Hang up':'end','Message':'message','Send SMS':'send','Send again':'send','Close':'close','SIM':'sim','Dial':'keypad','Messages':'message','Latest':'refresh','Older':'left','Previous':'left','Next':'right','Refresh':'refresh','SD card':'sd','Save on SIM':'check','Enable modem':'signal','Unlock SIM with PIN':'check','⌫':'backspace','+':'new','Refresh SD':'refresh','Preview selected':'right','Import preview to SIM':'sim','Export SIM to SD':'sd'}


class ScreenDeck(tk.Frame):
    """One live screen at a time, with a bounded slide and no nested event loop.

    A new navigation cancels the previous animation. Widgets stay alive, so an
    asynchronous service callback cannot accidentally clear a different draft.
    """
    def __init__(self,parent):
        super().__init__(parent,bg=parent.cget('bg'),bd=0,highlightthickness=0)
        self.pages={};self.current=None;self.job=None;self.epoch=0
        self.bind('<Destroy>',self._destroy,add='+')

    def add(self,name):
        if name in self.pages:raise ValueError('Duplicate screen')
        page=tk.Frame(self,bg=self.cget('bg'),bd=0,highlightthickness=0)
        self.pages[name]=page
        return page

    def _cancel(self):
        self.epoch+=1
        if self.job is not None:
            try:self.after_cancel(self.job)
            except tk.TclError:pass
            self.job=None

    def _destroy(self,event):
        if event.widget is self:self._cancel()

    def show(self,name,*,back=False,animate=True):
        page=self.pages[name]
        if self.current==name:return
        first=self.current is None
        self._cancel();epoch=self.epoch
        for other in self.pages.values():other.place_forget()
        self.current=name
        distance=(-1 if back else 1)*min(48,max(12,self.winfo_width()//12))
        duration=.18
        start=time.monotonic()
        def frame():
            if epoch!=self.epoch or not self.winfo_exists():return
            progress=min(1.,(time.monotonic()-start)/duration)
            # Cubic ease-out: gentle movement, no overshoot that clips controls.
            x=round(distance*(1.-progress)**3)
            page.place(x=x,y=0,relwidth=1,relheight=1);page.lift()
            if progress<1:self.job=self.after(16,frame)
            else:self.job=None
        if first or not animate:
            page.place(x=0,y=0,relwidth=1,relheight=1);page.lift()
        else:frame()


class CommsWindow(Window):
    def __init__(self,title):
        self.accent = ALICE if title == 'Alice' else ACCENT
        self._keyboard_build=False
        super().__init__(title)
        self.root.configure(bg=BG);self.body.configure(bg=BG);self.keyboard.configure(bg=BG)
        self.message_label.configure(bg=BG,fg=MUTED,font=face(12),anchor='w')
        self.message.set('Connecting to device services…')
        # The dashboard translates its reserved left-edge swipe into Escape.
        # Handle nested views locally; never send a network operation on Back.
        self.root.bind('<Escape>',self._gesture_back,add='+')

    def _gesture_back(self,_event=None):
        if self.focused is not None:
            self.hide_keyboard()
        elif self.active_contacts is not None:
            self.active_contacts.close()
        else:
            self.back_view()
        return 'break'

    def back_view(self):
        pass  # Root view: the system pause menu owns application exit.

    def card(self,parent,title=None,subtitle=None):
        frame=tk.Frame(parent,bg=CARD,highlightbackground=BORDER,highlightthickness=1,padx=12,pady=9)
        if title:self.label(frame,title,font=face(16,True),anchor='w').pack(fill='x',pady=(0,5))
        if subtitle:self.label(frame,subtitle,font=face(12),fg=MUTED,anchor='w').pack(fill='x',pady=(0,6))
        return frame

    def button(self,parent,label,command,**kw):
        if self._keyboard_build:
            kw.update(font=face(14,True),pady=4,bg=PANEL,fg=FG)
            return super().button(parent,label,command,**kw)
        glyph=kw.pop('glyph',ICONS.get(label));tone=kw.pop('tone','normal');height=kw.pop('height',42)
        return Action(parent,label,command,glyph=glyph,tone=tone,height=height,accent=self.accent,**kw)

    def draw_keyboard(self,numeric=False):
        self._keyboard_build=True
        try:super().draw_keyboard(numeric)
        finally:self._keyboard_build=False

    def card_list(self,parent,*,empty='Nothing here yet',on_select=None,row_height=64,activate_on_step=True):
        return CardList(parent,empty=empty,on_select=on_select,row_height=row_height,activate_on_step=activate_on_step,accent=self.accent)

    def entry(self,parent,**kw):
        kw.setdefault('font',face(15));kw.setdefault('bg',PANEL);kw.setdefault('fg',FG);kw.setdefault('insertbackground',FG)
        return super().entry(parent,**kw)

    def app_header(self, parent, title, subtitle, glyph, accent=ACCENT):
        row = self.frame(parent)
        row.pack(fill="x", pady=(0, 8))
        tile = tk.Canvas(row, bg=BG, width=50, height=50, bd=0, highlightthickness=0)
        tile.pack(side="left", padx=(0, 12))
        rounded(tile, 1, 1, 48, 48, 15, ALICE_SURFACE if accent == ALICE else STATUS_SURFACE)
        if glyph == 'message':
            rounded(tile, 17, 19, 25, 17, 7, '#8972cc')
            tile.create_polygon(32, 35, 39, 40, 39, 33, fill='#8972cc')
            rounded(tile, 8, 12, 28, 19, 8, accent)
            tile.create_polygon(11, 28, 11, 35, 19, 29, fill=accent)
            for x in (16, 22, 28):
                tile.create_oval(x-1.5, 20, x+1.5, 23, fill=BG, outline='')
        else:
            icon(tile, glyph, 8, 12, 28, accent)
            if glyph == 'call':
                for x, height in ((26, 3), (31, 6), (36, 4), (41, 2)):
                    tile.create_line(x, 16-height, x, 16+height, width=2,
                                     capstyle='round', fill=accent)
        col = self.frame(row)
        col.pack(side="left", fill="x", expand=True)
        self.label(col, subtitle, font=face(10, True), fg=accent, anchor="w").pack(anchor="w")
        self.label(col, title, font=face(26, True), fg=FG, anchor="w").pack(anchor="w")
        return row

    def header_status(self, header, text, accent=ACCENT):
        badge = self.label(header, text, font=face(12, True), fg=accent,
                           bg=ALICE_SURFACE if accent == ALICE else STATUS_SURFACE,
                           anchor="e", justify="right", wraplength=205, padx=10, pady=6)
        badge.pack(side="right", padx=(8, 0))
        def fit_badge(event):
            badge.configure(wraplength=max(96, min(270, event.width // 2 - 22)))
        header.bind("<Configure>", fit_badge, add="+")
        return badge

    def command_strip(self, parent):
        strip = self.frame(parent)
        strip.pack(fill="x", pady=(0, 9))
        return strip

    def section_title(self, parent, title, subtitle=None, *, accent=ACCENT):
        text = self.frame(parent)
        self.label(text, title, font=face(20, True), anchor="w").pack(fill="x")
        if subtitle:
            self.label(text, subtitle, font=face(12), fg=accent, anchor="w").pack(fill="x", pady=(2, 0))
        return text

    def track_editor(self, editor, callback):
        def edited(_event=None):
            if editor.edit_modified():
                editor.edit_modified(False)
                callback()
        editor.bind("<<Modified>>", edited, add="+")
        editor.edit_modified(False)


class BubbleHistory(tk.Canvas):
    """A message feed with individually sized rounded bubbles and swipe scrolling."""
    def __init__(self,parent,empty='Choose a conversation to read your messages.'):
        super().__init__(parent,bg=CARD,highlightthickness=0,bd=0,height=1,width=1,takefocus=1)
        self.rows=[];self.empty=empty;self.total=1;self.press=None
        self.body_font=tkfont.Font(root=parent,font=face(15));self.meta_font=tkfont.Font(root=parent,font=face(11))
        self.bind('<Configure>',self.resize)
        self.bind('<ButtonPress-1>',self._down);self.bind('<B1-Motion>',self._drag);self.bind('<ButtonRelease-1>',lambda e:setattr(self,'press',None))
        self.bind('<Button-4>',lambda e:self.yview_scroll(-2,'units'));self.bind('<Button-5>',lambda e:self.yview_scroll(2,'units'))
        self.bind('<MouseWheel>',lambda e:self.yview_scroll(-2 if e.delta>0 else 2,'units'))
        self.bind('<Up>',lambda e:self.yview_scroll(-2,'units'));self.bind('<Down>',lambda e:self.yview_scroll(2,'units'))
        self.configure(yscrollincrement=12)

    def resize(self,_event=None):
        self._render(preserve=True)

    def _down(self,event):
        self.focus_set();self.press=(event.y,self.canvasy(0))

    def _drag(self,event):
        if self.press and self.total>self.winfo_height():
            self.yview_moveto(max(0,self.press[1]+self.press[0]-event.y)/self.total)

    def set_messages(self,rows,preserve=False):
        rows=[dict(row) for row in rows]
        if rows==self.rows and preserve:return
        self.rows=rows;self._render(preserve)

    def _render(self,preserve):
        old=self.yview();w,h=self.winfo_width(),self.winfo_height();self.delete('art')
        if w<20 or h<2:return
        y=8;limit=max(32,int(w*.77)-24)
        if not self.rows:
            icon(self,'message',w/2-16,max(4,h/2-37),32,MUTED)
            self.create_text(w/2,max(38,h/2+13),text=self.empty,width=max(10,w-24),justify='center',font=self.body_font,fill=MUTED,tags='art')
        for row in self.rows:
            outgoing=row.get('direction')=='outgoing'
            body=str(row.get('text',''))+('…' if row.get('truncated') else '')
            meta='You' if outgoing else row.get('display_name') or row.get('number') or 'Unknown sender'
            stamp=timestamp(row.get('timestamp'))
            if stamp:meta+=' · '+stamp
            if outgoing and row.get('state'):meta+=' · '+str(row['state']).replace('_',' ').capitalize()
            self.create_text(w-12 if outgoing else 12,y,text=fit(meta,self.meta_font,w-24),anchor='ne' if outgoing else 'nw',font=self.meta_font,fill=MUTED,tags='art')
            y+=19
            # Measure actual wrapped text, then create a rounded background sized to it.
            text_id=self.create_text(12,y+9,text=body or ' ',anchor='nw',font=self.body_font,fill=BG if outgoing else FG,width=limit,tags='art')
            box=self.bbox(text_id);bw=min(w-24,max(64,box[2]-box[0]+22));bh=max(35,box[3]-box[1]+18)
            x=w-12-bw if outgoing else 12
            self.coords(text_id,x+10,y+8)
            rounded(self,x,y,bw,bh,16,ALICE if outgoing else PANEL,tag='art')
            self.tag_raise(text_id)
            y+=bh+14
        self.total=max(h,y+8);self.configure(scrollregion=(0,0,w,self.total))
        self.yview_moveto(old[0] if preserve and old and old[-1]<.98 else 1)
