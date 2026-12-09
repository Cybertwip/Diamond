// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Read-only projection of the modem/Wi-Fi broker's atomic status snapshot.
// Missing, malformed, or stale measurements must never produce signal bars.
use std::{fs::File,io::Read,path::Path};
#[derive(Clone,Copy,Debug,Default,PartialEq,Eq)]
pub struct Radio {
    pub available:bool,pub registered:bool,pub quality:Option<u8>,
    pub wifi_connected:bool,pub wifi_dbm:Option<i32>,
}
pub fn parse(text:&str,boottime_ms:u64)->Option<Radio> {
    if text.len()>1024{return None;}
    let mut values=std::collections::HashMap::new();
    for line in text.lines() {
        let(key,value)=line.split_once('=')?;
        if values.insert(key,value).is_some(){return None;}
    }
    if values.get("version")!=Some(&"1"){return None;}
    let flag=|name|match *values.get(name)? {"0"=>Some(false),"1"=>Some(true),_=>None};
    let updated:u64=values.get("updated_boottime_ms")?.parse().ok()?;
    if updated>boottime_ms.saturating_add(1000)||boottime_ms.saturating_sub(updated)>15_000{return None;}
    let available=flag("available")?;
    let registered=flag("registered")?&&available;
    let recent=flag("recent")?;
    let quality=match *values.get("quality")? {"unknown"=>None,value=>Some(value.parse::<u8>().ok().filter(|v|*v<=100)?)};
    let wifi_connected=flag("wifi_connected")?;
    let wifi_dbm=match *values.get("wifi_dbm")? {"unknown"=>None,value=>Some(value.parse::<i32>().ok().filter(|v|(-127..=0).contains(v))?)};
    Some(Radio{available,registered,quality:quality.filter(|_|available&&registered&&recent),
        wifi_connected,wifi_dbm:wifi_dbm.filter(|_|wifi_connected)})
}
pub fn uptime_ms(text:&str)->Option<u64> {
    let value=text.split_whitespace().next()?;
    let(seconds,fraction)=value.split_once('.').unwrap_or((value,""));
    if !seconds.bytes().all(|c|c.is_ascii_digit())||!fraction.bytes().all(|c|c.is_ascii_digit()){return None;}
    let seconds=seconds.parse::<u64>().ok()?;
    let milliseconds=format!("{fraction:0<3}").get(..3)?.parse::<u64>().ok()?;
    seconds.checked_mul(1000)?.checked_add(milliseconds)
}
pub fn read(path:&Path,boottime_ms:Option<u64>)->Radio {
    let result=(|| {
        let mut text=String::new();
        File::open(path).ok()?.take(1025).read_to_string(&mut text).ok()?;
        parse(&text,boottime_ms?)
    })();
    result.unwrap_or_default()
}
#[cfg(test)]
mod tests {
    use super::*;
    const SNAPSHOT:&str="version=1\navailable=1\nregistered=1\nquality=67\nrecent=1\nwifi_connected=1\nwifi_dbm=-60\nupdated_boottime_ms=12000\n";
    #[test]
    fn actual_recent_measurements_are_the_only_source_of_bars() {
        let state=parse(SNAPSHOT,12_100).unwrap();
        assert_eq!(state.quality,Some(67));assert_eq!(state.wifi_dbm,Some(-60));
        assert_eq!(parse(&SNAPSHOT.replace("recent=1","recent=0"),12_100).unwrap().quality,None);
        assert_eq!(parse(&SNAPSHOT.replace("registered=1","registered=0"),12_100).unwrap().quality,None);
        assert_eq!(parse(&SNAPSHOT.replace("available=1","available=0"),12_100).unwrap().quality,None);
        assert_eq!(parse(&SNAPSHOT.replace("quality=67","quality=0"),12_100).unwrap().quality,Some(0));
        assert_eq!(parse(&SNAPSHOT.replace("quality=67","quality=unknown"),12_100).unwrap().quality,None);
        assert_eq!(parse(&SNAPSHOT.replace("wifi_connected=1","wifi_connected=0"),12_100).unwrap().wifi_dbm,None);
    }
    #[test]
    fn stale_restarted_malformed_or_out_of_range_reports_are_unknown() {
        for text in [SNAPSHOT.replace("quality=67","quality=101"),SNAPSHOT.replace("wifi_dbm=-60","wifi_dbm=1"),
            SNAPSHOT.replace("version=1","version=2"),format!("{SNAPSHOT}recent=0\n"),SNAPSHOT.replace("recent=1\n","")] {
            assert_eq!(parse(&text,12_100),None);
        }
        assert_eq!(parse(SNAPSHOT,27_001),None);assert_eq!(parse(SNAPSHOT,1_000),None);
        assert_eq!(uptime_ms("12.34 80.00"),Some(12_340));assert_eq!(uptime_ms("12 0"),Some(12_000));
        assert_eq!(uptime_ms("nan 0"),None);
    }
}
