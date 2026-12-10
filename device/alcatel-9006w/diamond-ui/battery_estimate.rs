// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Read-only voltage estimate for the measured stock 100kΩ TCP032B2 cell.
// Loaded terminal voltage is not OCV: always label the result approximate.
// This table must never be used to control charging or infer remaining time.
const SOC: [i32; 31] = [100, 95, 90, 85, 80, 75, 70, 65, 60, 55, 50, 45, 40, 35, 30, 25, 20, 16, 13, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1, 0];
const TEMP_C: [i32; 7] = [-20, 0, 25, 40, 45, 55, 60];
const MV: [[i32; 7]; 31] = [
    [4162, 4158, 4155, 4150, 4150, 4147, 4146],
    [4088, 4100, 4100, 4098, 4098, 4097, 4096],
    [4036, 4058, 4060, 4057, 4056, 4054, 4054],
    [3977, 4008, 4018, 4016, 4016, 4015, 4016],
    [3935, 3966, 3981, 3982, 3982, 3980, 3980],
    [3900, 3931, 3953, 3950, 3950, 3948, 3948],
    [3870, 3900, 3924, 3923, 3922, 3920, 3920],
    [3841, 3870, 3898, 3897, 3896, 3894, 3894],
    [3816, 3845, 3860, 3867, 3867, 3866, 3865],
    [3796, 3823, 3824, 3824, 3824, 3822, 3824],
    [3780, 3804, 3806, 3806, 3806, 3804, 3805],
    [3766, 3788, 3792, 3790, 3791, 3790, 3790],
    [3752, 3775, 3780, 3780, 3780, 3778, 3778],
    [3736, 3764, 3770, 3770, 3770, 3768, 3768],
    [3720, 3752, 3764, 3760, 3758, 3754, 3752],
    [3702, 3736, 3753, 3746, 3744, 3736, 3734],
    [3680, 3719, 3733, 3725, 3723, 3716, 3712],
    [3658, 3708, 3705, 3697, 3695, 3688, 3685],
    [3637, 3699, 3684, 3676, 3674, 3667, 3666],
    [3622, 3692, 3680, 3673, 3670, 3664, 3662],
    [3614, 3688, 3680, 3672, 3670, 3664, 3660],
    [3602, 3683, 3678, 3670, 3668, 3662, 3660],
    [3590, 3676, 3676, 3668, 3666, 3660, 3658],
    [3574, 3668, 3673, 3665, 3663, 3657, 3654],
    [3556, 3654, 3666, 3658, 3655, 3648, 3644],
    [3534, 3630, 3644, 3633, 3632, 3620, 3614],
    [3504, 3595, 3600, 3586, 3584, 3568, 3565],
    [3462, 3542, 3535, 3520, 3521, 3502, 3500],
    [3396, 3461, 3444, 3429, 3432, 3412, 3411],
    [3276, 3328, 3300, 3282, 3290, 3267, 3267],
    [3000, 3000, 3000, 3000, 3000, 3000, 3000],
];

pub fn estimate(uv:u32,temp_decic:i32,id_ohms:u32)->Option<u32> {
    if !(95_000..=105_000).contains(&id_ohms) || !(3_000_000..=4_300_000).contains(&uv)
       || !(TEMP_C[0]*10..=TEMP_C[TEMP_C.len()-1]*10).contains(&temp_decic) {return None;}
    let hi=(1..TEMP_C.len()).find(|&i| temp_decic<=TEMP_C[i]*10)?;
    let lo=hi-1;
    let weight=temp_decic-TEMP_C[lo]*10;
    let span=(TEMP_C[hi]-TEMP_C[lo])*10;
    let row_mv=|row:usize| MV[row][lo]+(MV[row][hi]-MV[row][lo])*weight/span;
    let voltage=(uv/1000) as i32;
    if voltage>=row_mv(0) {return Some(100);}
    for row in 1..SOC.len() {
        let high=row_mv(row-1);let low=row_mv(row);
        if voltage>=low && high>low {
            return Some((SOC[row]+((voltage-low)*(SOC[row-1]-SOC[row])+(high-low)/2)/(high-low)).clamp(0,100) as u32);
        }
    }
    Some(0)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn exact_table_points(){assert_eq!(estimate(3_806_000,250,100_000),Some(50));assert_eq!(estimate(4_155_000,250,100_000),Some(100));}
    #[test] fn unsupported_cell_or_sensor(){assert_eq!(estimate(3_710_000,247,0),None);assert_eq!(estimate(3_710_000,999,100_000),None);assert_eq!(estimate(0,250,100_000),None);}
}
