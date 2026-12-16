// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Captured Kionix/MPU6050 alternatives. Missing/ambiguous sensors leave manual
// landscape rotation available. Each sensor has its own stock mount matrix.
use super::fbdev::Rotation;
use std::{fs,io,path::Path,time::{Duration,Instant}};

const MPU_MATRIX:[f32;9]=[1.,0.,0.,0.,-1.,0.,0.,0.,-1.];
const KIONIX_MATRIX:[f32;9]=[0.,1.,0.,1.,0.,0.,0.,0.,-1.];

fn sensor_matrix(name:&str)->Option<[f32;9]> {
    match name {"mpu6050"=>Some(MPU_MATRIX),"kxtj21009"|"kxtj9"=>Some(KIONIX_MATRIX),_=>None}
}

fn text(path:&Path)->io::Result<String> {
    let data=fs::read(path)?;
    if data.len()>256{return Err(io::Error::new(io::ErrorKind::InvalidData,"oversized IIO attribute"));}
    String::from_utf8(data).map(|value|value.trim().to_owned()).map_err(|_|io::Error::new(io::ErrorKind::InvalidData,"invalid IIO attribute"))
}

fn parse_matrix(value:&str)->Option<[f32;9]> {
    let values=value.split(|character:char|character==','||character==';'||character.is_whitespace())
        .filter(|token|!token.is_empty()).map(str::parse::<f32>).collect::<Result<Vec<_>,_>>().ok()?;
    let matrix:[f32;9]=values.try_into().ok()?;
    if matrix==MPU_MATRIX||matrix==KIONIX_MATRIX{Some(matrix)}else{None}
}

fn gravity_side(raw:[f32;3],scale:f32,matrix:[f32;9])->Option<Rotation> {
    if !scale.is_finite()||scale<=0.||scale>2.||raw.iter().any(|value|!value.is_finite()){return None;}
    let corrected:[f32;3]=std::array::from_fn(|row|(0..3).map(|column|matrix[row*3+column]*raw[column]*scale).sum());
    let [x,y,z]=corrected;let length=(x*x+y*y+z*z).sqrt();
    // Reject flat/portrait positions, free fall and a strong transient impact.
    // A nearly flat tablet cannot infer a 180-degree yaw from gravity.
    // For an inclined device, require in-plane dominance and hysteresis,
    // not that the in-plane component also exceed the normal component.
    if !(6.5..=12.5).contains(&length)||x.abs()<3.8||x.abs()<y.abs()+1.5 {return None;}
    // An accelerometer reports support acceleration upwards; logical screen
    // +Y points down. R90 maps logical +Y onto physical -X.
    Some(if x>0.{Rotation::R90}else{Rotation::R270})
}

pub fn read(root:&Path)->(Option<Rotation>,String) {
    let result=(||->io::Result<(Option<Rotation>,String)> {
        let mut selected=None;
        for entry in fs::read_dir(root)?.take(64) {
            let path=entry?.path();
            let name=text(&path.join("name")).unwrap_or_default();
            let Some(expected)=sensor_matrix(&name)else{continue;};
            if selected.is_some(){return Err(io::Error::other("multiple bound orientation sensors"));}
            selected=Some((path,name,expected));
        }
        let (path,name,expected)=selected.ok_or_else(||io::Error::new(io::ErrorKind::NotFound,"Kionix/MPU6050 unavailable"))?;
        let matrix=text(&path.join("in_accel_mount_matrix")).or_else(|_|text(&path.join("mount_matrix")))?;
        let matrix=parse_matrix(&matrix).filter(|matrix|*matrix==expected)
            .ok_or_else(||io::Error::other("sensor mount matrix is not the captured board orientation"))?;
        let number=|name:&str|->io::Result<f32>{text(&path.join(name))?.parse().map_err(|_|io::Error::other("invalid accelerometer value"))};
        let raw=[number("in_accel_x_raw")?,number("in_accel_y_raw")?,number("in_accel_z_raw")?];
        let side=gravity_side(raw,number("in_accel_scale")?,matrix);
        Ok((side,format!("{name}: {} (raw {:.0}, {:.0}, {:.0})",if side.is_some(){"landscape candidate"}else{"holding: flat or portrait"},raw[0],raw[1],raw[2])))
    })();
    result.unwrap_or_else(|error|(None,format!("Auto rotation unavailable: {error}")))
}

pub struct Stability {candidate:Option<(Rotation,Instant)>,last_change:Option<Instant>}
impl Stability {
    pub fn new()->Self{Self{candidate:None,last_change:None}}
    pub fn reset(&mut self){self.candidate=None;}
    pub fn sample(&mut self,side:Option<Rotation>,current:Rotation,now:Instant)->Option<Rotation> {
        // Only accept the other landscape side of the active panel. Pixi
        // uses 90/270 degrees and the native landscape J13 uses 0/180.
        let Some(side)=side.filter(|side|*side==current.opposite())else{self.reset();return None;};
        if self.last_change.is_some_and(|previous|now.duration_since(previous)<Duration::from_millis(900)){self.reset();return None;}
        match self.candidate {
            Some((candidate,started))if candidate==side&&now.duration_since(started)>=Duration::from_millis(500)=>{
                self.candidate=None;self.last_change=Some(now);Some(side)
            },Some((candidate,_))if candidate==side=>None,
            _=>{self.candidate=Some((side,now));None},
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const MATRIX:[f32;9]=[1.,0.,0.,0.,-1.,0.,0.,0.,-1.];
    #[test]
    fn known_matrix_and_gravity_only_produce_opposite_landscapes() {
        assert_eq!(parse_matrix("1, 0, 0; 0, -1, 0; 0, 0, -1"),Some(MATRIX));
        assert!(parse_matrix("1,0,0;0,1,0;0,0,1").is_none());
        assert_eq!(gravity_side([9.81,0.,0.],1.,MATRIX),Some(Rotation::R90));
        assert_eq!(gravity_side([-9.81,0.,0.],1.,MATRIX),Some(Rotation::R270));
        for point in [[0.,9.81,0.],[0.,0.,9.81],[0.,0.,0.],[20.,0.,0.],[f32::NAN,0.,0.]] {
            assert_eq!(gravity_side(point,1.,MATRIX),None);
        }
    }
    #[test]
    fn kionix_stock_axis_swap_produces_the_same_logical_landscapes() {
        assert_eq!(sensor_matrix("kxtj21009"),Some(KIONIX_MATRIX));
        assert_eq!(sensor_matrix("kxtj9"),Some(KIONIX_MATRIX));
        assert_eq!(gravity_side([0.,9.81,0.],1.,KIONIX_MATRIX),Some(Rotation::R90));
        assert_eq!(gravity_side([0.,-9.81,0.],1.,KIONIX_MATRIX),Some(Rotation::R270));
        assert_eq!(gravity_side([9.81,0.,0.],1.,KIONIX_MATRIX),None);
        assert_eq!(gravity_side([0.,0.,9.81],1.,KIONIX_MATRIX),None);
        assert_eq!(gravity_side([0.,4.9,8.5],1.,KIONIX_MATRIX),Some(Rotation::R90));
        assert_eq!(gravity_side([0.,-4.9,8.5],1.,KIONIX_MATRIX),Some(Rotation::R270));
        assert!(sensor_matrix("unidentified-accelerometer").is_none());
    }
    #[test]
    fn bound_kionix_reads_its_own_matrix_and_rejects_ambiguous_devices() {
        let root=std::env::temp_dir().join(format!("diamond-orientation-{}",std::process::id()));
        let path=root.join("iio:device0");fs::create_dir_all(&path).unwrap();
        for (key,value) in [("name","kxtj21009"),("in_accel_mount_matrix","0,1,0;1,0,0;0,0,-1"),
                            ("in_accel_scale","0.009582"),("in_accel_x_raw","0"),
                            ("in_accel_y_raw","1024"),("in_accel_z_raw","0")] {
            fs::write(path.join(key),value).unwrap();
        }
        assert_eq!(read(&root).0,Some(Rotation::R90));
        fs::write(path.join("in_accel_y_raw"),"-1024").unwrap();
        assert_eq!(read(&root).0,Some(Rotation::R270));
        fs::write(path.join("in_accel_y_raw"),"0").unwrap();
        fs::write(path.join("in_accel_x_raw"),"1024").unwrap();
        assert_eq!(read(&root).0,None);
        fs::write(path.join("in_accel_x_raw"),"0").unwrap();
        fs::write(path.join("in_accel_y_raw"),"1024").unwrap();
        fs::write(path.join("in_accel_mount_matrix"),"1,0,0;0,-1,0;0,0,-1").unwrap();
        assert!(read(&root).1.contains("mount matrix"));
        fs::write(path.join("in_accel_mount_matrix"),"0,1,0;1,0,0;0,0,-1").unwrap();
        fs::create_dir_all(root.join("iio:device1")).unwrap();
        fs::write(root.join("iio:device1/name"),"mpu6050").unwrap();
        assert!(read(&root).1.contains("multiple bound"));
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn native_landscape_requires_a_stable_half_turn() {
        let mut state = Stability::new();
        let now = Instant::now();
        assert_eq!(state.sample(Some(Rotation::R180), Rotation::R0, now), None);
        assert_eq!(state.sample(Some(Rotation::R180), Rotation::R0, now + Duration::from_millis(500)), Some(Rotation::R180));
        assert_eq!(state.sample(Some(Rotation::R0), Rotation::R180, now + Duration::from_millis(800)), None);
        assert_eq!(state.sample(Some(Rotation::R90), Rotation::R180, now + Duration::from_secs(2)), None);
    }

    #[test]
    fn side_must_hold_still_and_recent_changes_have_hysteresis() {
        let mut state=Stability::new();let now=Instant::now();
        assert_eq!(state.sample(Some(Rotation::R270),Rotation::R90,now),None);
        assert_eq!(state.sample(Some(Rotation::R270),Rotation::R90,now+Duration::from_millis(499)),None);
        assert_eq!(state.sample(Some(Rotation::R270),Rotation::R90,now+Duration::from_millis(500)),Some(Rotation::R270));
        assert_eq!(state.sample(Some(Rotation::R90),Rotation::R270,now+Duration::from_millis(800)),None);
        assert_eq!(state.sample(Some(Rotation::R0),Rotation::R270,now+Duration::from_secs(5)),None);
        assert_eq!(state.sample(None,Rotation::R270,now+Duration::from_secs(6)),None);
    }
}
