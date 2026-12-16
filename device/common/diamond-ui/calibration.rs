// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// A measured normalized evdev -> native-panel adjustment. The kernel first
// applies the stock-derived GT967 mounting transform. Display rotation is
// applied only after this adjustment. Guide samples bypass both UI operations.
// Axis ranges identify resolution, not the panel's physical orientation.
use super::{fbdev::Rotation, input::Touch};

pub const SAMPLE_MAX:i32=1_000_000;
// v1/v2 were measured against an evdev basis that omitted the GT967 mounting
// transform and advertised the panel dimensions as controller ranges. Those
// matrices must be measured again after the kernel correction, not replayed.
const ENCODING:&str="v3-kernel-native-panel";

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

    fn measured(raw: &[(f64,f64)], target: &[(f64,f64)]) -> Option<Self> {
        if raw.len()!=5 || target.len()!=5 { return None; }
        // Collect every cross before deciding that the mapping is invalid.
        // In particular, the third release must never silently send the user
        // back to cross one. Try each well-spread triple and independently
        // validate its two held-out points; no guessed orientation is applied.
        let mut best: Option<(f64,Self)>=None;
        for a in 0..3 {for b in a+1..4 {for c in b+1..5 {
            let Some(candidate)=Self::fit(&[raw[a],raw[b],raw[c]],&[target[a],target[b],target[c]]) else {continue;};
            let mut maximum: f64=0.;
            let mut total=0.;
            for (point,expected) in raw.iter().zip(target) {
                let [a,b,c,d,e,f]=candidate.coefficients;
                // Validate the unbounded transform. Clipping a bad sample to
                // an edge must not disguise a failed independent check.
                let error=(a*point.0+b*point.1+c-expected.0)
                    .hypot(d*point.0+e*point.1+f-expected.1);
                maximum=maximum.max(error);total+=error*error;
            }
            if maximum<=0.045 && best.is_none_or(|(score,_)|total<score) {
                best=Some((total,candidate));
            }
        }}}
        best.map(|(_,candidate)|candidate)
    }

    pub fn encode(self) -> String {
        let [a,b,c,d,e,f]=self.coefficients;
        format!("{ENCODING},{a:.8},{b:.8},{c:.8},{d:.8},{e:.8},{f:.8}")
    }

    pub fn parse(text: &str) -> Option<Self> {
        let mut values=text.split(',');
        if values.next()!=Some(ENCODING) { return None; }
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
            pressed:None,dragged:false,message:"Touch the cross, then lift your finger." }
    }
    pub fn step(&self) -> usize { self.raw.len().min(4) }
    pub fn target(&self) -> (i32,i32) { self.targets[self.step()] }
    pub fn contact_received(&self) -> bool { self.pressed.is_some() }
    fn physical_point(&self, point:(i32,i32)) -> (f64,f64) {
        let (w,h)=self.physical;
        let (x,y)=self.rotation.to_physical(point.0.max(0) as usize,point.1.max(0) as usize,w,h);
        (x as f64/(w-1) as f64,y as f64/(h-1) as f64)
    }
    pub fn restart(&mut self) {
        self.raw.clear();self.pressed=None;self.dragged=false;
        self.message="Touch the cross, then lift your finger.";
    }
    fn retry(&mut self) {
        self.restart();self.message="The taps did not line up. Please try all five crosses again.";
    }
    // Coordinates are normalized controller samples in 0..=SAMPLE_MAX,
    // explicitly NOT mapped dashboard points. Only targets use physical_point.
    pub fn touch_raw(&mut self, touch:Touch) -> Option<Calibration> {
        let raw_point=|x:i32,y:i32| ((x as f64/SAMPLE_MAX as f64),(y as f64/SAMPLE_MAX as f64));
        match touch {
            Touch::Cancel=>{
                if self.pressed.is_some() {
                    eprintln!("Diamond touch calibration: tap={}/5 canceled; release all fingers and repeat this cross",self.step()+1);
                    self.message="Touch interrupted. Lift all fingers, then tap this cross again.";
                }
                self.pressed=None;self.dragged=false;
            },
            Touch::Down(x,y)=>{
                self.pressed=Some(raw_point(x,y));self.dragged=false;
                eprintln!("Diamond touch calibration: tap={}/5 down raw={:?}; waiting for release",self.step()+1,self.pressed.unwrap());
                self.message="Touch received. Lift your finger to accept this cross.";
            },
            Touch::Move(x,y)=>if let Some(start)=self.pressed {
                let point=raw_point(x,y);
                self.dragged|=(point.0-start.0).hypot(point.1-start.1)>0.06;
            },
            Touch::Up(x,y)=>{
                let Some(start)=self.pressed.take() else{return None;};
                let end=raw_point(x,y);
                if self.dragged||(start.0-end.0).hypot(start.1-end.1)>0.06 {
                    eprintln!("Diamond touch calibration: tap={}/5 rejected drag; start={start:?} end={end:?}",self.step()+1);
                    self.message="Use one short tap on the cross, without dragging.";return None;
                }
                // Use the actual first contact, matching the pointer click anchor.
                // Lifting a finger can move its reported centroid.
                let point=start;
                eprintln!("Diamond touch calibration: tap={}/5 received raw={point:?} target={:?}",self.step()+1,self.physical_point(self.target()));
                self.raw.push(point);
                if self.raw.len()==5 {
                    let targets:Vec<_>=self.targets.iter().map(|&p|self.physical_point(p)).collect();
                    if let Some(candidate)=Calibration::measured(&self.raw,&targets) {
                        eprintln!("Diamond touch calibration: all five samples validated; {}",candidate.encode());
                        return Some(candidate);
                    }
                    eprintln!("Diamond touch calibration: five-point fit rejected; samples={:?}; targets={targets:?}; retrying all crosses",self.raw);
                    self.retry();return None;
                }
                if !self.raw.is_empty(){self.message="Good. Touch the next cross, then lift your finger.";}
            },
        }
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sample(guide:&Guide,point:(i32,i32))->(i32,i32){let(x,y)=guide.physical_point(point);((x*SAMPLE_MAX as f64).round() as i32,(y*SAMPLE_MAX as f64).round() as i32)}
    #[test]
    fn five_taps_recover_each_axis_swap_and_inversion_in_both_landscapes() {
        for rotation in [Rotation::R90,Rotation::R270] {
            for swapped in [false,true] {for flip_x in [false,true] {for flip_y in [false,true] {
                let mut guide=Guide::new(1024,600,rotation);
                let mut result=None;
                for target in guide.targets {
                    let (mut x,mut y)=guide.physical_point(target);
                    if flip_x{x=1.-x;}if flip_y{y=1.-y;}if swapped{std::mem::swap(&mut x,&mut y);}
                    let(x,y)=((x*SAMPLE_MAX as f64).round() as i32,(y*SAMPLE_MAX as f64).round() as i32);
                    assert!(guide.touch_raw(Touch::Down(x,y)).is_none());
                    result=guide.touch_raw(Touch::Up(x,y));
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
    fn calibration_uses_first_contact_not_release_centroid() {
        for rotation in [Rotation::R90,Rotation::R270] {
            let mut guide=Guide::new(1024,600,rotation);
            let mut result=None;
            for target in guide.targets {
                let (x,y)=sample(&guide,target);
                guide.touch_raw(Touch::Down(x,y));
                // The release centroid has drifted 1.5% in both axes.
                result=guide.touch_raw(Touch::Up(x+15_000,y+15_000));
            }
            let result=result.expect("five first-contact samples must fit");
            let (x,y)=result.apply(0.33,0.67);
            assert!((x-0.33).abs()<0.001 && (y-0.67).abs()<0.001);
        }
    }
    #[test]
    fn invalid_or_missed_crosses_never_persist_a_transform() {
        let mut guide=Guide::new(1024,600,Rotation::R90);
        for step in 0..5 {
            guide.touch_raw(Touch::Down(500,300));assert_eq!(guide.touch_raw(Touch::Up(500,300)),None);
            assert_eq!(guide.step(),if step<4 {step+1}else{0});
        }
        assert_eq!(guide.step(),0);
        for target in guide.targets[..3].to_vec(){let target=sample(&guide,target);guide.touch_raw(Touch::Down(target.0,target.1));guide.touch_raw(Touch::Up(target.0,target.1));}
        assert_eq!(guide.step(),3);
        guide.touch_raw(Touch::Down(500,300));assert_eq!(guide.touch_raw(Touch::Up(500,300)),None);
        assert_eq!(guide.step(),4);
        let last=sample(&guide,guide.target());guide.touch_raw(Touch::Down(last.0,last.1));assert_eq!(guide.touch_raw(Touch::Up(last.0,last.1)),None);
        assert_eq!(guide.step(),0);
        for bad in ["v3-kernel-native-panel,NaN,0,0,0,1,0","v3-kernel-native-panel,0,0,0,0,0,0","v3-kernel-native-panel,1,0,8,0,1,0","v3-kernel-native-panel,1,0,0,0,1,0,9","v1,1,0,0,0,1,0","v2,1,0,0,0,1,0","v2-raw-normalized-to-native-panel,0,-1,1,1,0,0"] {
            assert!(Calibration::parse(bad).is_none());
        }
    }
    #[test]
    fn every_cross_waits_for_release_and_shows_contact_acknowledgement() {
        let mut guide=Guide::new(1024,600,Rotation::R90);
        for step in 0..5 {
            let point=sample(&guide,guide.target());
            assert!(!guide.contact_received());
            assert_eq!(guide.touch_raw(Touch::Down(point.0,point.1)),None);
            assert!(guide.contact_received());assert!(guide.message.contains("Lift"));
            for _ in 0..4 {assert_eq!(guide.touch_raw(Touch::Move(point.0,point.1)),None);assert_eq!(guide.step(),step);}
            let result=guide.touch_raw(Touch::Up(point.0,point.1));
            assert!(!guide.contact_received());
            if step<4 {assert_eq!(result,None);assert_eq!(guide.step(),step+1);}else{assert!(result.is_some());}
        }
    }
    #[test]
    fn fit_checks_every_sample_and_cannot_hide_bad_values_by_clipping() {
        let targets=[(0.1,0.1),(0.9,0.1),(0.9,0.9),(0.1,0.9),(0.5,0.5)];
        assert_eq!(Calibration::measured(&targets,&targets),Some(Calibration::default()));
        for index in 0..5 {
            let mut raw=targets;raw[index]=(0.03,0.05);
            assert_eq!(Calibration::measured(&raw,&targets),None,"bad point {index}");
        }
        assert_eq!(Calibration::measured(&targets[..3],&targets[..3]),None);
    }
    #[test]
    fn dragging_multitouch_or_a_release_without_a_new_press_does_not_advance() {
        let mut guide=Guide::new(1024,600,Rotation::R90);
        assert_eq!(guide.touch_raw(Touch::Up(128,143)),None);
        guide.touch_raw(Touch::Down(128,143));guide.touch_raw(Touch::Move(900000,500000));guide.touch_raw(Touch::Up(128,143));
        assert_eq!(guide.step(),0);
        guide.touch_raw(Touch::Down(128,143));guide.touch_raw(Touch::Cancel);guide.touch_raw(Touch::Up(128,143));
        assert_eq!(guide.step(),0);
    }
}
