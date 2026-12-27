// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Rasterize vector facets at the actual output dimensions. The CPU fallback
// caches its static background and uses four coverage samples only at edges.
use super::super::Screen;
use diamond_j36::boot_splash::{self,Viewport,Facet,Spinner,Style};

fn viewport(screen:&Screen) -> Viewport {
    let view=Viewport::new(screen.width,screen.height).expect("validated display dimensions");
    // The J13 renderer retains everything outside its centered 384px tile.
    // Keep both the gem and the ring's outer glow inside that tile.
    if cfg!(feature="joinet-j13") && (screen.width,screen.height)==(1024,600) {
        view.limit_artwork_height(456)
    } else {view}
}

pub struct Scene {viewport:Viewport,base:Vec<u8>,width:usize,height:usize,first:bool}
impl Scene {
    pub fn new(screen:&mut Screen)->Self {
        let viewport=viewport(screen);
        let gpu=screen.gpu.take();
        background(screen,viewport);caption(screen,viewport,boot_splash::message(8,false));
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
            background(screen,self.viewport);caption(screen,self.viewport,boot_splash::message(8,false));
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
        for facet in boot_splash::facets(8,phase,Style { zoom: 85, tint: [248, 255, 255] }) {
            draw_facet(screen,self.viewport,facet);
        }
        draw_spinner(screen,self.viewport,phase);
        self.first=false;
    }
    pub fn invalidate(&mut self){self.first=true;}
}

/// The live application surface and its swipe preview use the same artwork.
pub fn draw_application_spinner(screen:&mut Screen,elapsed_seconds:f32) {
    draw_system_spinner(screen,elapsed_seconds,"STARTING APPLICATION");
}

/// The same Diamond geometry and spin cadence for application and power transitions.
pub fn draw_system_spinner(screen:&mut Screen,elapsed_seconds:f32,label:&str) {
    let viewport=viewport(screen);
    let phase=boot_splash::spin_phase((elapsed_seconds.max(0.)*1_000_000.) as u128);
    background(screen,viewport);caption(screen,viewport,label);
    for facet in boot_splash::facets(6,phase,Style {zoom:85,tint:[248,255,255]}) {draw_facet(screen,viewport,facet);}
    draw_spinner(screen,viewport,phase);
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
fn caption(screen:&mut Screen,viewport:Viewport,text:&str) {
    // Use the same 5x7/Unicode boot glyphs and two-design-pixel sizing as
    // J36, scaled from their original logical positions rather than UI font.
    let(_,bottom,_,_)=viewport.artwork_bounds();
    let label=diamond_j36::localization::translate(text);
    let scale=2usize.min((640/(6*label.chars().count().max(1))).max(1));
    let count=label.chars().count().min(640/(6*scale));
    let start=(640-count*6*scale)/2;
    for (i,ch) in label.chars().take(count).enumerate(){
        let unicode=diamond_j36::font::unicode_glyph(ch);
        let glyph=diamond_j36::font::glyph(ch);
        // Adjacent design pixels share an exact projected boundary. Batch
        // horizontal runs and both rows of double-size 5x7 glyphs. This
        // keeps the original artwork without six GPU vertices per pixel.
        let rows=if unicode.is_some(){1}else{scale};
        for dy in (0..7*scale).step_by(rows) {
            let set=|dx:usize|if let Some(bits)=&unicode{bits[dy*16/(7*scale)]&(1<<(15-dx*16/(6*scale)))!=0}
                else{dx/scale<5&&glyph[dy/scale]&(1<<(4-dx/scale))!=0};
            let mut dx=0;
            while dx<6*scale {
                if !set(dx){dx+=1;continue;}
                let first=dx;
                while dx<6*scale&&set(dx){dx+=1;}
                let x=start+i*6*scale+first;let y=365+dy;
                let(a,b)=point(viewport,(x as i32*16,y as i32*16));
                let(c,d)=point(viewport,((x+dx-first) as i32*16,(y+rows) as i32*16));
                if c/16>a/16&&d/16>b/16{screen.rect(a/16,b/16,c/16-a/16,d/16-b/16,0xfff1f2f4);}
            }
        }
    }
    debug_assert!(bottom<=screen.height);
}

fn draw_spinner(screen: &mut Screen, viewport: Viewport, phase: usize) {
    let ring = Spinner::new(viewport, phase);
    let Some(gpu) = &mut screen.gpu else {
        ring.rasterize(|x, y, color| screen.pixel(x as i32, y as i32, color));
        return;
    };
    // Interpolate the shading between concentric strips on the GPU. Keep
    // samples close together on the bright rim and wider apart in the glow.
    // The J13 sends the entire mesh through a socket on every update.
    // At its 15px radius a 20-sided rim differs by less than 0.2px.
    const SPOKES: usize = if cfg!(feature="joinet-j13") {20} else {64};
    #[cfg(feature="joinet-j13")]
    const OFFSETS: [f32;7] = [-10., -2.5, -1.25, 0., 1.25, 2.5, 10.];
    #[cfg(not(feature="joinet-j13"))]
    const OFFSETS: [f32;9] = [-10., -4., -2.25, -1., 0., 1., 2.25, 4., 10.];
    let spoke = |i: usize| {
        let (sin, cos) = (i as f32 * core::f32::consts::TAU / SPOKES as f32).sin_cos();
        OFFSETS.map(|offset| {
            let radius = Spinner::RADIUS + offset;
            let (x, y) = (cos*radius, sin*radius);
            ((ring.center.0 + x*ring.scale, ring.center.1 + y*ring.scale), ring.color(x, y))
        })
    };
    let mut prev = spoke(0);
    for i in 1..=SPOKES {
        let next = spoke(i % SPOKES);
        for j in 1..next.len() {
            let (a, b, c, d) = (prev[j-1], prev[j], next[j], next[j-1]);
            for (point, color) in [a, b, c, a, c, d] {
                // Keep the glowing arc in the same translucent batch as the facets.
                gpu.vertex(point, color, (-1., -1.), 255./256., screen.width, screen.height);
            }
        }
        prev = next;
    }
}
fn color(light:u32,source_y:i32)->u32 {
    let highlight=(48-(source_y-145).abs()/2).max(0) as u32;
    let shade=(light+highlight).min(255);
    ((shade*248/255)<<16)|(shade<<8)|(shade+8).min(255)
}
fn draw_facet(screen:&mut Screen,viewport:Viewport,facet:Facet) {
    let p=facet.points.map(|p|point(viewport,p));
    if let Some(gpu)=&mut screen.gpu {
        // The same L1 edge rim as the J36 rasterizer, expressed as an inset
        // triangle and three nonoverlapping rim quads. MSAA handles its edges.
        let src=facet.points.map(|(x,y)|(x as f32/16.,y as f32/16.));
        let area=((src[1].0-src[0].0)*(src[2].1-src[0].1)-(src[1].1-src[0].1)*(src[2].0-src[0].0)).abs();
        if area<0.0001{return;}
        let weights:[f32;3]=std::array::from_fn(|i|{let a=src[(i+1)%3];let b=src[(i+2)%3];((a.0-b.0).abs()+(a.1-b.1).abs())/area});
        let remaining=1.-weights.iter().sum::<f32>();
        let outer=p.map(|(x,y)|(x as f32/16.,y as f32/16.));
        let rim_alpha=(facet.opacity+62).min(240) as f32/256.;
        if remaining<=0. {
            for point in outer{gpu.vertex(point,0xeaf3ff,(-1.,-1.),rim_alpha,screen.width,screen.height);}
            return;
        }
        let base=(outer.iter().zip(weights).map(|(p,w)|p.0*w).sum::<f32>(),outer.iter().zip(weights).map(|(p,w)|p.1*w).sum::<f32>());
        let inner=outer.map(|(x,y)|(base.0+remaining*x,base.1+remaining*y));
        for i in 0..3 {let j=(i+1)%3;
            for point in [outer[i],outer[j],inner[j],outer[i],inner[j],inner[i]] {
                gpu.vertex(point,0xeaf3ff,(-1.,-1.),rim_alpha,screen.width,screen.height);
            }
        }
        let(top,bottom,_,_)=viewport.artwork_bounds();
        for point in inner {
            let y=((point.1-top as f32)*480./(bottom-top) as f32) as i32;
            gpu.vertex(point,color(facet.light,y),(-1.,-1.),facet.opacity as f32/256.,screen.width,screen.height);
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
    let(vtop,vbottom,vleft,vright)=viewport.artwork_bounds();
    let rim_width=((vright-vleft) as i64*16/640).max(1);
    let rim_limits=edges.map(|(a,b)|(a.0.abs_diff(b.0)+a.1.abs_diff(b.1)) as i64*rim_width);
    for y in top..=bottom {
        let values=edges.map(|(a,b)|edge(a,b,(left*16+8,y*16+8))*sign);
        let Some((start,end))=span(values,rim.map(|n|-n)) else {continue;};
        let inner=span(values,rim);
        let inside_rim=span(values,rim_limits);
        let native_y=(y as usize).saturating_sub(vtop)*480/(vbottom-vtop);
        let shade=color(facet.light,native_y as i32);
        for x in start..end {
            let full=inner.is_some_and(|(a,b)|x>=a&&x<b);
            let coverage=if full {4} else {
                [(4,4),(12,4),(4,12),(12,12)].iter().filter(|&&(dx,dy)|
                    edges.iter().all(|&(a,b)|edge(a,b,(x*16+dx,y*16+dy))*sign>=0)).count() as u32
            };
            if coverage==0 {continue;}
            let near_edge=!inside_rim.is_some_and(|(a,b)|x>=a&&x<b);
            let (shade,opacity)=if near_edge{(0xeaf3ff,(facet.opacity+62).min(240))}else{(shade,facet.opacity)};
            let alpha=opacity*coverage/4;let inv=256-alpha;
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
