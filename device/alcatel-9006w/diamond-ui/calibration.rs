// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// A measured touch transform, independent of framebuffer size and rotation.
// Axis ranges identify resolution, not the panel's physical orientation.
use super::{fbdev::Rotation, input::Touch};

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Calibration { coefficients: [f64; 6] }

impl Default for Calibration {
    fn default() -> Self { Self { coefficients: [1., 0., 0., 0., 1., 0.] } }
}

impl Calibration {
    pub fn apply(self, x: f64, y: f64) -> (f64, f64) {
        let [a,b,c,d,e,f] = self.coefficients;
        ((a*x+b*y+c).clamp(0.,1.), (d*x+e*y+f).clamp(0.,1.))
    }

    fn checked(coefficients: [f64; 6]) -> Option<Self> {
        if coefficients.iter().any(|v| !v.is_finite() || v.abs() > 2.) { return None; }
        let [a,b,c,d,e,f] = coefficients;
        let determinant = a*e-b*d;
        if !(0.35..=2.5).contains(&determinant.abs()) || c.abs()>1.25 || f.abs()>1.25 { return None; }
        // Reject wildly skewed/offset input or taps that did not span the panel.
        for (x,y) in [(0.,0.),(1.,0.),(0.,1.),(1.,1.)] {
            if !(-0.25..=1.25).contains(&(a*x+b*y+c)) || !(-0.25..=1.25).contains(&(d*x+e*y+f)) { return None; }
        }
        Some(Self { coefficients })
    }

    fn fit(raw: &[(f64,f64)], target: &[(f64,f64)]) -> Option<Self> {
        if raw.len()!=3 || target.len()!=3 { return None; }
        let [(x0,y0),(x1,y1),(x2,y2)] = [raw[0],raw[1],raw[2]];
        let determinant = (x1-x0)*(y2-y0)-(x2-x0)*(y1-y0);
        if !determinant.is_finite() || determinant.abs()<0.15 { return None; }
        let solve = |z0:f64,z1:f64,z2:f64| {
            let a=((z1-z0)*(y2-y0)-(z2-z0)*(y1-y0))/determinant;
            let b=((x1-x0)*(z2-z0)-(x2-x0)*(z1-z0))/determinant;
            (a,b,z0-a*x0-b*y0)
        };
        let (a,b,c)=solve(target[0].0,target[1].0,target[2].0);
        let (d,e,f)=solve(target[0].1,target[1].1,target[2].1);
        Self::checked([a,b,c,d,e,f])
    }

    pub fn encode(self) -> String {
        let [a,b,c,d,e,f]=self.coefficients;
        format!("v1,{a:.8},{b:.8},{c:.8},{d:.8},{e:.8},{f:.8}")
    }

    pub fn parse(text: &str) -> Option<Self> {
        let mut values=text.split(',');
        if values.next()!=Some("v1") { return None; }
        let mut coefficients=[0.;6];
        for value in &mut coefficients { *value=values.next()?.parse().ok()?; }
        if values.next().is_some() { return None; }
        Self::checked(coefficients)
    }
}

pub struct Guide {
    targets: [(i32,i32);5],
    raw: Vec<(f64,f64)>,
    physical: (usize,usize),
    rotation: Rotation,
    candidate: Option<Calibration>,
    pressed: Option<(f64,f64)>,
    dragged: bool,
    pub message: &'static str,
}

impl Guide {
    pub fn new(width: usize, height: usize, rotation: Rotation) -> Self {
        let w=width as i32; let h=height as i32;
        let left=w/8;let right=w-left-1;
        let top=78+(h-78)/8;let bottom=h-(h-78)/8-1;
        Self { targets:[(left,top),(right,top),(right,bottom),(left,bottom),(w/2,(top+bottom)/2)],
            raw:Vec::with_capacity(5),physical:rotation.logical_size(width,height),rotation,
            candidate:None,pressed:None,dragged:false,message:"Touch the cross, then lift your finger." }
    }
    pub fn step(&self) -> usize { self.raw.len().min(4) }
    pub fn target(&self) -> (i32,i32) { self.targets[self.step()] }
    fn physical_point(&self, point:(i32,i32)) -> (f64,f64) {
        let (w,h)=self.physical;
        let (x,y)=self.rotation.to_physical(point.0.max(0) as usize,point.1.max(0) as usize,w,h);
        (x as f64/(w-1) as f64,y as f64/(h-1) as f64)
    }
    pub fn restart(&mut self) {
        self.raw.clear();self.pressed=None;self.dragged=false;self.candidate=None;
        self.message="Touch the cross, then lift your finger.";
    }
    fn retry(&mut self) {
        self.restart();self.message="The taps did not line up. Please try all five crosses again.";
    }
    pub fn touch(&mut self, touch:Touch) -> Option<Calibration> {
        match touch {
            Touch::Cancel=>{self.pressed=None;self.dragged=false;},
            Touch::Down(x,y)=>{self.pressed=Some(self.physical_point((x,y)));self.dragged=false;},
            Touch::Move(x,y)=>if let Some(start)=self.pressed {
                let point=self.physical_point((x,y));
                self.dragged|=(point.0-start.0).hypot(point.1-start.1)>0.06;
            },
            Touch::Up(x,y)=>{
                let Some(start)=self.pressed.take() else{return None;};
                let end=self.physical_point((x,y));
                if self.dragged||(start.0-end.0).hypot(start.1-end.1)>0.06 {
                    self.message="Use one short tap on the cross, without dragging.";return None;
                }
                let point=((start.0+end.0)/2.,(start.1+end.1)/2.);
                if let Some(candidate)=self.candidate {
                    let mapped=candidate.apply(point.0,point.1);
                    let expected=self.physical_point(self.target());
                    if (mapped.0-expected.0).hypot(mapped.1-expected.1)>0.045 {self.retry();return None;}
                }
                self.raw.push(point);
                if self.raw.len()==3 {
                    let targets:Vec<_>=self.targets[..3].iter().map(|&p|self.physical_point(p)).collect();
                    self.candidate=Calibration::fit(&self.raw,&targets);
                    if self.candidate.is_none(){self.retry();}
                }
                if self.raw.len()==5 {return self.candidate;}
                if !self.raw.is_empty(){self.message="Good. Touch the next cross, then lift your finger.";}
            },
        }
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn five_taps_recover_each_axis_swap_and_inversion_in_both_landscapes() {
        for rotation in [Rotation::R90,Rotation::R270] {
            for swapped in [false,true] {for flip_x in [false,true] {for flip_y in [false,true] {
                let mut guide=Guide::new(1024,600,rotation);
                let mut result=None;
                for target in guide.targets {
                    let (mut x,mut y)=guide.physical_point(target);
                    if flip_x{x=1.-x;}if flip_y{y=1.-y;}if swapped{std::mem::swap(&mut x,&mut y);}
                    let physical=((x*599.).round() as usize,(y*1023.).round() as usize);
                    let (lx,ly)=rotation.from_physical(physical.0,physical.1,600,1024);
                    assert!(guide.touch(Touch::Down(lx as i32,ly as i32)).is_none());
                    result=guide.touch(Touch::Up(lx as i32,ly as i32));
                }
                let calibration=result.expect("five measured taps must complete");
                let (mut x,mut y)=(0.31,0.68);
                if flip_x{x=1.-x;}if flip_y{y=1.-y;}if swapped{std::mem::swap(&mut x,&mut y);}
                let corrected=calibration.apply(x,y);
                assert!((corrected.0-0.31).abs()<0.004 && (corrected.1-0.68).abs()<0.004);
                let loaded=Calibration::parse(&calibration.encode()).unwrap();
                assert!((loaded.apply(x,y).0-corrected.0).abs()<1e-6);
            }}}
        }
    }
    #[test]
    fn invalid_or_missed_crosses_never_persist_a_transform() {
        let mut guide=Guide::new(1024,600,Rotation::R90);
        for _ in 0..3 {guide.touch(Touch::Down(500,300));assert_eq!(guide.touch(Touch::Up(500,300)),None);}
        assert_eq!(guide.step(),0);
        for target in guide.targets[..3].to_vec(){guide.touch(Touch::Down(target.0,target.1));guide.touch(Touch::Up(target.0,target.1));}
        assert_eq!(guide.step(),3);
        guide.touch(Touch::Down(500,300));assert_eq!(guide.touch(Touch::Up(500,300)),None);
        assert_eq!(guide.step(),0);
        for bad in ["v1,NaN,0,0,0,1,0","v1,0,0,0,0,0,0","v1,1,0,8,0,1,0","v1,1,0,0,0,1,0,9","v2,1,0,0,0,1,0"] {
            assert!(Calibration::parse(bad).is_none());
        }
    }
    #[test]
    fn dragging_multitouch_or_a_release_without_a_new_press_does_not_advance() {
        let mut guide=Guide::new(1024,600,Rotation::R90);
        assert_eq!(guide.touch(Touch::Up(128,143)),None);
        guide.touch(Touch::Down(128,143));guide.touch(Touch::Move(900,500));guide.touch(Touch::Up(128,143));
        assert_eq!(guide.step(),0);
        guide.touch(Touch::Down(128,143));guide.touch(Touch::Cancel);guide.touch(Touch::Up(128,143));
        assert_eq!(guide.step(),0);
    }
}
