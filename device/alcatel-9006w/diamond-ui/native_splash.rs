// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Rasterize vector facets at the actual output dimensions. The CPU fallback
// caches its static background and uses four coverage samples only at edges.
use super::super::{Screen,text_width};
use mixos_j36::boot_splash::{self,Viewport,Facet,Style,VECTOR_SUBPIXEL};

pub struct Scene {viewport:Viewport,base:Vec<u8>,width:usize,height:usize,first:bool}
impl Scene {
    pub fn new(screen:&mut Screen)->Self {
        let viewport=Viewport::new(screen.width,screen.height).expect("validated display dimensions");
        let gpu=screen.gpu.take();
        background(screen,viewport);caption(screen,viewport);
        for pixel in screen.pixels.chunks_exact_mut(4){pixel[3]=255;}
        screen.gpu=gpu;
        Self{viewport,base:screen.pixels.clone(),width:screen.width,height:screen.height,first:true}
    }
    pub fn draw(&mut self,screen:&mut Screen,phase:usize) {
        assert_eq!((screen.width,screen.height),(self.width,self.height));
        if screen.gpu.is_some() {
            // Scene::new may have produced an unused first batch. Every frame
            // starts with a complete opaque background in native coordinates.
            screen.gpu.as_mut().unwrap().vertices.clear();
            background(screen,self.viewport);caption(screen,self.viewport);
        } else if self.first {
            screen.pixels.copy_from_slice(&self.base);
        } else {
            let(top,bottom,left,right)=self.viewport.animation_bounds();
            for y in top.saturating_sub(2)..(bottom+2).min(self.height) {
                let start=y*screen.stride+left.saturating_sub(2)*4;
                let end=y*screen.stride+(right+2).min(self.width)*4;
                screen.pixels[start..end].copy_from_slice(&self.base[start..end]);
            }
        }
        for facet in boot_splash::facets(8,phase,Style::DEFAULT) {
            draw_facet(screen,self.viewport,facet);
        }
        self.first=false;
    }
    pub fn invalidate(&mut self){self.first=true;}
}

fn point(viewport:Viewport,(x,y):(i32,i32))->(i32,i32) {
    let(top,bottom,left,right)=viewport.artwork_bounds();
    ((left as i64*16+x as i64*(right-left) as i64/640) as i32,
     (top as i64*16+y as i64*(bottom-top) as i64/480) as i32)
}
fn background(screen:&mut Screen,viewport:Viewport) {
    let(top,bottom,_,_)=viewport.artwork_bounds();
    let color=|y:usize| {
        let y=y.saturating_sub(top).min(bottom-top-1)*480/(bottom-top);
        let shade=14+(240usize.saturating_sub(y.abs_diff(240))/30) as u32;
        0xff000000|(shade<<16)|(shade<<8)|(shade+3)
    };
    let mut first=0;
    while first<screen.height {
        let shade=color(first);let mut end=first+1;
        while end<screen.height&&color(end)==shade {end+=1;}
        screen.rect(0,first as i32,screen.width as i32,(end-first) as i32,shade);
        first=end;
    }
}
fn caption(screen:&mut Screen,viewport:Viewport) {
    let(_,bottom,_,_)=viewport.artwork_bounds();
    let (_,y)=point(viewport,(0,365*16));
    let scale=(screen.height as i32/240).clamp(1,4);
    let text="STARTING DIAMOND";
    screen.text_case((screen.width as i32-text_width(text,scale))/2,y/16,text,scale,0xfff1f2f4);
    for i in 0..8 {
        let(a,b)=point(viewport,((269+i*14)*16,404*16));
        let(c,d)=point(viewport,((277+i*14)*16,408*16));
        screen.rect(a/16,b/16,((c-a)/16).max(1),((d-b)/16).max(1),0xffe2e5eb);
    }
    debug_assert!(bottom<=screen.height);
}
fn color(light:u32,source_y:i32)->u32 {
    let highlight=(48-(source_y-145).abs()/2).max(0) as u32;
    let shade=(light+highlight).min(255);
    ((shade*248/255)<<16)|(shade<<8)|(shade+8).min(255)
}
fn draw_facet(screen:&mut Screen,viewport:Viewport,facet:Facet) {
    let p=facet.points.map(|p|point(viewport,p));
    if let Some(gpu)=&mut screen.gpu {
        for (native,source) in p.into_iter().zip(facet.points) {
            gpu.vertex((native.0 as f32/16.,native.1 as f32/16.),color(facet.light,source.1/VECTOR_SUBPIXEL),
                (-1.,-1.),facet.opacity as f32/256.,screen.width,screen.height);
        }
        return;
    }
    let edge=|a:(i32,i32),b:(i32,i32),p:(i32,i32)|
        (b.0-a.0) as i64*(p.1-a.1) as i64-(b.1-a.1) as i64*(p.0-a.0) as i64;
    let sign=edge(p[0],p[1],p[2]).signum();if sign==0{return;}
    let left=(p.iter().map(|p|p.0).min().unwrap().div_euclid(16)-1).max(0);
    let right=(p.iter().map(|p|p.0).max().unwrap().div_euclid(16)+1).min(screen.width as i32-1);
    let top=(p.iter().map(|p|p.1).min().unwrap().div_euclid(16)-1).max(0);
    let bottom=(p.iter().map(|p|p.1).max().unwrap().div_euclid(16)+1).min(screen.height as i32-1);
    let edges=[(p[0],p[1]),(p[1],p[2]),(p[2],p[0])];
    let steps=edges.map(|(a,b)|(a.1-b.1) as i64*sign*16);
    let rim=edges.map(|(a,b)|(a.0.abs_diff(b.0)+a.1.abs_diff(b.1)) as i64*4);
    let span=|values:[i64;3],limits:[i64;3]|->Option<(i32,i32)> {
        let mut lo=0i64;let mut hi=(right-left) as i64;
        for i in 0..3 {
            let delta=values[i]-limits[i];let step=steps[i];
            if step>0 {lo=lo.max(-delta.div_euclid(step));}
            else if step<0 {hi=hi.min(delta.div_euclid(-step));}
            else if delta<0 {return None;}
        }
        (lo<=hi).then_some((left+lo as i32,left+hi as i32+1))
    };
    let(vtop,vbottom,_,_)=viewport.artwork_bounds();
    for y in top..=bottom {
        let values=edges.map(|(a,b)|edge(a,b,(left*16+8,y*16+8))*sign);
        let Some((start,end))=span(values,rim.map(|n|-n)) else {continue;};
        let inner=span(values,rim);
        let native_y=(y as usize).saturating_sub(vtop)*480/(vbottom-vtop);
        let shade=color(facet.light,native_y as i32);
        for x in start..end {
            let full=inner.is_some_and(|(a,b)|x>=a&&x<b);
            let coverage=if full {4} else {
                [(4,4),(12,4),(4,12),(12,12)].iter().filter(|&&(dx,dy)|
                    edges.iter().all(|&(a,b)|edge(a,b,(x*16+dx,y*16+dy))*sign>=0)).count() as u32
            };
            if coverage==0 {continue;}
            let alpha=facet.opacity*coverage/4;let inv=256-alpha;
            let at=y as usize*screen.stride+x as usize*4;
            let old=u32::from_le_bytes(screen.pixels[at..at+4].try_into().unwrap());
            let rb=(((old&0xff00ff)*inv+(shade&0xff00ff)*alpha)>>8)&0xff00ff;
            let g=(((old&0xff00)*inv+(shade&0xff00)*alpha)>>8)&0xff00;
            screen.pixels[at..at+4].copy_from_slice(&(0xff000000|rb|g).to_le_bytes());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs::File;
    #[test]
    fn cached_native_animation_equals_a_fresh_full_frame() {
        for(w,h)in[(640,480),(1024,600),(1280,720),(600,1024),(1001,601)] {
            let mut incremental=super::super::new_screen(File::open("/dev/null").unwrap(),w,h);
            let mut scene=Scene::new(&mut incremental);
            for phase in [0,17,128,203,511,999] {
                scene.draw(&mut incremental,phase);
                let mut full=super::super::new_screen(File::open("/dev/null").unwrap(),w,h);
                Scene::new(&mut full).draw(&mut full,phase);
                assert_eq!(incremental.pixels,full.pixels,"{w}x{h} phase{phase}");
                assert!(full.pixels.chunks_exact(4).all(|p|p[3]==255));
            }
        }
    }
    #[test]
    fn native_edges_are_not_an_enlarged_low_resolution_bitmap() {
        let mut native=super::super::new_screen(File::open("/dev/null").unwrap(),1280,720);
        Scene::new(&mut native).draw(&mut native,93);
        let mut old=vec![0;640*480];boot_splash::render_frame(&mut old,8,false,"STARTING DIAMOND",93);
        let viewport=Viewport::new(1280,720).unwrap();
        let(top,bottom,left,right)=viewport.animation_bounds();
        let differences=(top..bottom).flat_map(|y|(left..right).map(move|x|(x,y)))
            .filter(|&(x,y)|u32::from_le_bytes(native.pixels[(y*1280+x)*4..(y*1280+x+1)*4].try_into().unwrap())!=viewport.pixel(&old,x,y)).count();
        assert!(differences>1_000,"native facet edge pixels differ from bitmap scaling: {differences}");
    }
}
