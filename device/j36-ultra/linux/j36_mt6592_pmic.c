// SPDX-License-Identifier: GPL-2.0
/*
 * J36 Ultra MT6592 PMIC: battery gauge, linear charger, BC1.2 and power-off.
 *
 * Ported from PowerEngine/OS/MVII's mt6592_pmic.c, which is a from-scratch
 * reimplementation of the stock Android charging path measured against this
 * board.  Everything hardware-facing here -- every register offset, every
 * threshold, every ordering constraint -- came out of that file, and its comments
 * carry the account of how each one was established.  This file keeps the parts
 * of that account a reader of the Linux driver needs and drops the rest.
 *
 *
 * ── WHAT THIS EXISTS TO FIX ──
 *
 * Until now this kernel had no power_supply at all.  the Diamond dashboard's battery indicator
 * scans /sys/class/power_supply for a supply whose type is "Battery" and finds
 * nothing, so it draws nothing; the rootfs's own batt_led.service opens
 * /sys/class/power_supply/battery/capacity by path, fails, and is masked on the
 * kernel command line to keep it from spinning.  The supply registered here is
 * named literally `battery' so that both are answered at once: the Diamond dashboard matches on
 * the type and does not care about the name, and the LED daemon needs that exact
 * path and nothing else.
 *
 *
 * ── THE ONE FACT THAT SHAPES EVERYTHING ──
 *
 * There is no power-path FET on this PMIC family.  VBAT *is* VSYS.  Every live
 * ADC channel that looks like it measures the cell is actually measuring the
 * system rail, and with a cable in, the system rail is whatever the charger's CV
 * loop is holding it at.  So:
 *
 *   - a terminal voltage read through a rest curve says "full" at any real state
 *     of charge, which is why the published percentage is an integrator seeded
 *     from the wakeup OCV latch and not a lookup (see j36_gauge_percent);
 *   - the charge current cannot be had from the difference of two independently
 *     filtered channels, because the common mode both share is the thing that
 *     moves; it comes from the median of ADJACENT-PAIR differences instead;
 *   - the charger's own output is the rail that powers the board, so the CV
 *     setpoint may be raised but must never be lowered below the node -- a sweep
 *     downwards killed a cell-less board in under a millisecond;
 *   - there is deliberately no POWER_SUPPLY_PROP_PRESENT.  Presence is not
 *     decidable here.  BATON is armed because stock arms it, and it decides
 *     nothing.
 *
 *
 * ── WHAT CHANGED IN THE PORT ──
 *
 * MVII runs inside a frame pump that must never block, so its AUXADC conversion
 * and its BC1.2 classification are both non-blocking state machines advanced one
 * step per call.  Here they run on a workqueue, which may sleep, so both collapse
 * into straight-line code: a conversion is write-the-request-bit-low,
 * write-it-high, wait a millisecond, read the data register, and the whole 660 ms
 * BC1.2 run executes inline on the plug edge.  Three consequences worth naming:
 *
 *   1. BATSNS and ISENSE are converted back to back inside one poll, so their
 *      adjacency is structural.  MVII has to check a conversion sequence number
 *      to prove a pair was not formed across a third channel or across a plug
 *      event; that bookkeeping is gone.
 *   2. The gauge advances exactly once per poll, so MVII's generation counter --
 *      which existed to stop a status bar redrawing at 60 Hz from driving the
 *      slew at 60 Hz -- is gone too.  get_property serves a snapshot.
 *   3. The 1 ms AUXADC settle is usleep_range() and not msleep().  ARM here is
 *      HZ=100, so msleep(1) would be 10-20 ms and each poll converts three
 *      channels.
 *
 * The charger watchdog's separate 500 ms kick timer is also gone: TD is the 4 s
 * window and the poll re-arms the charger every second, which feeds it four times
 * per window from the one place that was already doing the arming.
 *
 *
 * ── THE PERI CLOCK GATE, WHICH CAN TAKE THE BOARD DOWN ──
 *
 * BC1.2's comparator is in the PMIC, but the D+/D- mux is one bit in the USB PHY
 * at 0x11210800, and that window is behind the PERI clock gate.  On MediaTek an
 * APB access to a gated peripheral does not fault -- it stalls the bus until the
 * watchdog resets the board.  So this driver clears PDN0 itself before it ever
 * touches the PHY window, with the same blunt write j36_mt6592_usb_phy makes, and
 * skips BC1.2 entirely when either phandle is absent.  Without a classification
 * the charger runs at the 450 mA CS_VTH default, which is what stock LK does and
 * never changes; it charges, just not fast.
 *
 * The other half of that interaction runs the other way, and THAT half is not
 * cosmetic.  This file used to worry only about a phy_init() landing inside a
 * BC1.2 run and cutting the probe short -- a misclassification, worth nothing.
 * The direction that matters is the reverse: a BC1.2 run landing on a LIVE USB
 * SESSION.  hw_bc11_init sets the mux bit and the classification then holds
 * D+/D- for some six hundred milliseconds, driving pull-ups, pull-downs and a
 * voltage source onto them.  There is no version of that a device survives.  On
 * this board the OTG port is a host for the whole uptime, so plugging the DC
 * charger in did exactly that: online went 0 -> 1, the classifier took the data
 * lines away from the link, and every enumerated device fell off the bus.
 *
 * Runtime detection is requested by MUSB only in fixed peripheral mode,
 * with external OTG VBUS present and the D+ pull-up still disabled. The
 * PMIC poll never takes ownership of data lines. A separate DC input
 * does not advertise a USB current rating, so retains the default ceiling.
 *
 * ── AND THE VBUS INTERLOCK, WHICH WAS SOLVING THE RIGHT PROBLEM THE WRONG WAY ──
 *
 * A J36 Ultra has two connectors: a DC inlet, which charges and has no data lines
 * in it, and an OTG port, which carries the data and sources 5 V off DRVVBUS --
 * GPIO pad 15, raised by j36_mt6592_usb_phy through an external switch fed from
 * VBAT.  What was never established is whether the two 5 V nets MEET.  CHRIN is
 * one pin, so the charger block only ever watches one of them, and MVII's LK is
 * blunt about which: it "decides all of this from a charger block that only ever
 * saw the OTG port", and it arms the input path before it looks at CHRDET
 * precisely "so the DC port gets [it] whether or not it drives the detect
 * comparator".
 *
 * This driver was first written on the strongest form of that -- one socket doing
 * both jobs -- and held the charger off for as long as the pad was up.  The pad is
 * up from the moment the USB modules load until the board is switched off (vbus=1:
 * "the port has no reason to stand down"), so the charger was held off for the
 * whole uptime: CAPACITY falling, CURRENT_NOW at -35 mA, STATUS Discharging, with
 * a charger plugged in.  And not merely mis-reported -- j36_charger_arm() took the
 * same value, so nothing was charging.
 *
 * That proved the interlock must never reach the ARM.  It did not prove the nets
 * are separate, and the bug below says they are not.  The interlock itself is off
 * by default and lives behind chrin_shared; the pad is still read, still published
 * through usb/vbus_sourcing, and still what the veto below leans on.
 *
 *
 * ── AND THEN THE CABLE COULD GO IN BUT NEVER COME OUT ──
 *
 * With the interlock gone the board charged, and the plug edge was reported once
 * and then never again: pull the cable and the driver went on saying VBUS present
 * and went on publishing a charging status for the rest of the uptime.
 *
 * The first diagnosis was that this driver had latched the bit itself.  CHRDET is
 * bit 5 of CHR_CON0, CHR_CON0 also holds VCDT_HV_EN and CHR_EN, and pwrap has no
 * bitwise write -- so every one of those writes is a sixteen-bit word carrying the
 * comparators back down with it at whatever they read.  Writes now mask off the
 * bits the charger FSM owns (j36_pmic_ro_bits(), applied in j36_pmic_write() and
 * j36_pmic_update() rather than at the call sites), which is right on its own
 * terms and worth keeping.  IT WAS NOT THE BUG.  MVII's charger_rmw() writes the
 * whole word back, comparators and all, on the same silicon, and sees the cable
 * come out.
 *
 * The bit is not stuck.  IT IS HONEST, AND THIS BOARD IS DRIVING ITS OWN CHARGER
 * INPUT.  DRVVBUS is up for the whole uptime, CHRIN is on that net, and a
 * comparator watching a pin this board holds high says "supply present" because a
 * supply is present -- ours.  The charger still charges, because a real charger on
 * the same net wins; only the falling edge is gone, which is exactly the shape of
 * the report.
 *
 * So the poll converts AUXADC channel 4 every pass, and while DRVVBUS is up it
 * requires the input to CLEAR THE PACK before it will call it a charger: a switch
 * fed from VBAT cannot put more on that net than VBAT, and a charger always does.
 * See the thresholds at J36_VCHR_ABSENT_MV.
 *
 * THE VETO REACHES j36_charger_arm() IN ONE STATE AND NO OTHER.  It moves the
 * report, the plug edge, the gauge and the ladder unconditionally; it takes the
 * charge path down only when the pad is up AND the input measures at the pack,
 * which is the one arrangement where arming the charger does something actively
 * harmful rather than merely useless.  CHRIN is the port's own net, so a charger
 * enabled against our own DRVVBUS is a CSDAC sinking up to CS_VTH out of the 5 V
 * the port is sourcing -- pack, through the load switch, into the charger, back
 * into the pack.  It charges nothing and it takes the port's whole current
 * headroom with it, which a mouse survives and a hub does not.
 *
 * Everywhere else the arm still gets the raw CHRDET, so the failure that must
 * never happen again -- a board that does not charge -- needs a real charger to
 * measure below the pack on channel 4 before it can occur, and vchr_veto=0 is
 * still the one-line way out of it.  See the arm call site for the full
 * argument.
 */

#include <linux/bitops.h>
#include <linux/cpu.h>
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/err.h>
#include <linux/io.h>
#include <linux/kernel.h>	/* scnprintf; 6.9 moved it to sprintf.h, which
				 * kernel.h still pulls in, so this spelling is
				 * the one that does not care which we build on */
#include <linux/kmsg_dump.h>
#include <linux/ktime.h>
#include <linux/math64.h>
#include <linux/minmax.h>
#include <linux/module.h>
#include <linux/moduleparam.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/of_address.h>
#include <linux/platform_device.h>
#include <linux/power_supply.h>
#include <linux/reboot.h>
#include <linux/rtc.h>
#include <linux/spinlock.h>
#include <linux/sysfs.h>	/* ATTRIBUTE_GROUPS and sysfs_emit for the one
				 * custom attribute this driver publishes */
#include <linux/workqueue.h>

#include "j36_battery_curve.h"
#include "j36_mt6592_pmic.h"

/* ── module parameters ───────────────────────────────────────────────────────
 *
 * Most of these exist to be turned OFF from an insmod line, because /init loads
 * this from the vfat BOOT partition and a card that has been made unbootable by one
 * of them is fixed by editing boot.conf on any machine that reads SD cards.  A
 * kernel-cmdline `modname.param=' would not do: that only reaches modules built
 * into the image, and this one is loadable.
 */
static unsigned int poll_ms;
module_param(poll_ms, uint, 0644);
MODULE_PARM_DESC(poll_ms, "gauge poll interval in ms (0 = use the device tree)");

static bool charge = true;
module_param(charge, bool, 0444);
MODULE_PARM_DESC(charge, "arm the charger (0 = read-only gauge, no charger writes)");

static bool bc11;
module_param(bc11, bool, 0444);
MODULE_PARM_DESC(bc11, "allow MUSB-coordinated runtime BC1.2 detection");

/* Board policy: OTG is a data connector, not a charging input. */
static bool dc_only = true;
module_param(dc_only, bool, 0444);
MODULE_PARM_DESC(dc_only, "Use the DC inlet for charging; observe OTG VBUS separately");

static bool bc11_boot;
module_param(bc11_boot, bool, 0444);
MODULE_PARM_DESC(bc11_boot, "classify an attached charger once before the USB controller is loaded");

/*
 * The one parameter here that is off rather than on, and the only one whose
 * default is a statement about the board's wiring rather than about this driver.
 *
 * A J36 Ultra has two connectors: a DC inlet with no data lines, and an OTG port,
 * which is what DRVVBUS switches.  Which of the two CHRIN senses is the question
 * this parameter used to answer with a guess, and the answer turns out to be "the
 * one DRVVBUS is on" -- see the second half of the block comment at the top of
 * this file.
 *
 * IT STAYS OFF ANYWAY, and that is not a contradiction.  What this parameter does
 * is hold the CHARGER off while the pad is up, and that is wrong on this board
 * whichever net CHRIN is on: the pad is up for the whole uptime, so the charger
 * would be off for the whole uptime, which is the bug that cost a board its charge
 * once already.  The shared net is now handled where it belongs -- in the poll,
 * against a measurement, and without touching the arm.
 *
 * So this is left for the board where holding off really is the right response:
 * one socket, no DC inlet at all, where arming the charger against our own boost
 * would be the cell charging itself through two conversions and a stick plugged in
 * genuinely means no charger can be there.  0644, and the poll re-reads it, so it
 * can be answered without a reload.
 */
static bool chrin_shared;
module_param(chrin_shared, bool, 0644);
MODULE_PARM_DESC(chrin_shared,
		 "hold the CHARGER off while DRVVBUS is up, for a board whose only "
		 "socket is the USB one (default 0: this board also has a DC inlet, "
		 "and the shared-net case is handled by the VCHR bar instead)");

/*
 * The escape hatch on the AUXADC cross-check, and the reason it has one.
 *
 * The check reads the charger input on channel 4 and refuses to believe a CHRDET
 * that claims a cable while the input measures below the bar -- a fixed 3000 mV
 * with the port down, the pack plus a margin with it up.  That is a second
 * instrument on the same pin, which is the whole point, but it is a second
 * instrument with its own divider constants, and if those are wrong for this board
 * it will read low on a charger that is really there.
 *
 * WHAT THAT COSTS IS THE DISPLAY, AND -- WHILE DRVVBUS IS UP -- THE CHARGE PATH.
 * A wrong veto with the pad down still only shows Discharging on a board that is
 * charging perfectly well, because the arm takes the raw bit there.  With the pad
 * up the arm is held off too, because that is the state where arming against our
 * own 5 V sinks the port; so on this board a divider constant that reads low
 * would stop the pack filling, and that makes this parameter a safety valve again
 * as well as a way to answer "the gauge is lying" without a rebuild.
 *
 * So, 0644.  A console that reports Discharging with a charger in it, with
 * "treating the cable as out" in dmesg and a millivolt figure that does not match a
 * meter on the inlet, is this check being wrong; write 0 here and the report is
 * back to the bare comparator on the next poll.  The read-only masking in
 * j36_pmic_write()/j36_pmic_update() is independent of this and stays either way.
 */
static bool vchr_veto = true;
module_param(vchr_veto, bool, 0644);
MODULE_PARM_DESC(vchr_veto,
		 "let a measured charger input below the bar overrule a CHRDET that "
		 "claims a cable (default 1; moves the report always, and the charge "
		 "path only while DRVVBUS is up, where a charger armed against our "
		 "own 5 V would sink the port -- set 0 if the ADC scaling on this "
		 "board reads low)");

static bool poweroff = true;
module_param(poweroff, bool, 0444);
MODULE_PARM_DESC(poweroff, "register the RTC BBPU power-off handler");

/* Return to LK charge park if VBUS keeps the SoC alive after RTC power-off. */
static bool chgreboot = true;
module_param(chgreboot, bool, 0444);
MODULE_PARM_DESC(chgreboot,
		 "return to LK charge park when external power holds the rail up after power-off");

/* ── PWRAP (the PMIC wrapper), WACS2 ─────────────────────────────────────────
 *
 * The same transport j36_mt6592_input uses for the volume keys' AUXADC channel,
 * and the same stale-WFVLDCLR recovery at the top of every transaction: a
 * transaction abandoned by anyone leaves the state machine holding a result
 * nobody read, and the next reader has to clear it before it can start.
 */
#define J36_PWRAP_WACS2_CMD		0x009c
#define J36_PWRAP_WACS2_RDATA		0x00a0
#define J36_PWRAP_WACS2_VLDCLR		0x00a4
#define J36_PWRAP_FSM_IDLE		0x0
#define J36_PWRAP_FSM_WFVLDCLR		0x6
#define J36_PWRAP_STATE_SHIFT		16
#define J36_PWRAP_STATE_MASK		0x7
#define J36_PWRAP_INIT_DONE		BIT(21)
#define J36_PWRAP_POLL_LIMIT		10000

/* ── AUXADC ──────────────────────────────────────────────────────────────────
 *
 * RQST0 bit 4 is RG_VBUF_EN and is NOT a channel select: it is the buffer in
 * front of the divider chain, set once and latched.  CON's low nine bits are the
 * request list, and a conversion is launched by writing the channel's bit low and
 * then high -- the edge is the strobe.  The data register's READY bit is STICKY:
 * it stays set from the previous conversion, so the millisecond of settling is
 * not optional and cannot be replaced by polling READY.  That 1 ms is the
 * vendor's own blind msleep(1), and every attempt here to shorten it has produced
 * a reading from the conversion before.
 */
#define J36_ADC_RQST0			0x0758
#define J36_ADC_RQST0_VBUF_EN		BIT(4)
#define J36_ADC_CON			0x076e
#define J36_ADC_BATSNS_CHANNEL		7
#define J36_ADC_BATSNS_DATA		0x0714
#define J36_ADC_ISENSE_CHANNEL		6	/* the system side of the shunt */
#define J36_ADC_ISENSE_DATA		0x0716
#define J36_ADC_VCHR_CHANNEL		4	/* VCDT, the charger input */
#define J36_ADC_VCHR_DATA		0x0718
#define J36_ADC_HW_OCV_DATA		0x0724	/* the wakeup latch; no request bit */
#define J36_ADC_HW_OCV_TUNE_MV		8
#define J36_ADC_READY			BIT(15)
#define J36_ADC_VALUE_MASK		0x7fff	/* the whole 15-bit field */
#define J36_ADC_VALUE_BITS		15
#define J36_ADC_SETTLE_US		1000
#define J36_ADC_POLL_LIMIT		16

/*
 * ── THE FULL SCALE ON CHANNELS 6 AND 7, AND WHY IT IS A PRODUCT ─────────────
 *
 * MediaTek's PMIC_IMM_GetOneChannelValue is two formulas, one per divider arm:
 *
 *     mV = value * 1800 * 4 >> 15        channels 6 and 7   (BATSNS, ISENSE)
 *     mV = value * 1800     >> 15        channels 1,3,4,5,8
 *
 * and the cust-data initialiser those numbers come from holds them separately:
 * VOLTAGE_FULL_RANGE 1800 at +0x1a4, R_BAT_SENSE 4 at +0x1a8.  They are written
 * as two constants here for the same reason MVII's loader writes them as two --
 * the 1800 is the ADC's reference and the 4 is the resistor arm in front of it,
 * and folding them into one number is how the arm went missing.
 *
 * IT WAS 3600, WHICH IS HALF, AND THE BOARD SAID SO IN THREE PLACES.
 *
 *   The comment that used to sit here read "1800 mV full range, x4 divider arm:
 *   3600 mV full scale, which puts 19181 counts at 4214 mV".  1800 x 4 is 7200,
 *   and 19181 counts is 4214 mV only at 7200 -- at 3600 the same counts are
 *   2107.  The sentence carried its own refutation.
 *
 *   MVII's board reports POWER_SUPPLY_CONSTANT_CHARGE_VOLTAGE=4162000, read out
 *   of CHR_CON3 on this same PMIC.  A full-scale of 3600 cannot represent 4162
 *   mV AT ALL: the 15-bit field saturates at 3600, so a charged cell pegs the
 *   converter and every reading above three and a half volts is the same
 *   reading.  A scale a working battery cannot fit inside is not a scale.
 *
 *   And the measured number: VBAT 1925 mV, on a console that was running the
 *   panel, the GPU and eight A7s while it printed it.  This PMIC's own UVLO
 *   would have switched the board off long before 1.9 V.  Doubled it is 3850
 *   mV, which is an ordinary resting cell, and the gauge's 0% follows straight
 *   from the halving -- 1925 mV is far below J36_V_0PERCENT_TRACKING_MV, so the
 *   curve was being asked about a voltage no cell on this board has ever been
 *   at.
 *
 * The x1 arm below is untouched: channel 4 takes it, and the 330k/39k board
 * divider in front of that is what the two VCHR constants describe.
 *
 * If this ever needs backing out, it is one number -- put J36_ADC_R_BAT_SENSE
 * to 2 and the old behaviour returns, with the same arithmetic on show.
 */
#define J36_ADC_VOLTAGE_FULL_RANGE_MV	1800
#define J36_ADC_R_BAT_SENSE		4
#define J36_ADC_FULL_SCALE_MV		(J36_ADC_VOLTAGE_FULL_RANGE_MV * \
					 J36_ADC_R_BAT_SENSE)
#define J36_ADC_VCHR_FULL_SCALE_MV	1800
#define J36_VCHR_DIVIDER_NUM		369
#define J36_VCHR_DIVIDER_DEN		39
#define J36_R_SENSE_MOHM		68

/*
 * ══ THE SECOND OPINION ON THE CABLE, AND WHY IT ONLY EVER SAYS NO ══
 *
 * CHRDET is one bit from one comparator, and the register it sits in is one this
 * driver also writes -- so "the bit is stuck" is a failure mode it cannot report
 * about itself.  AUXADC channel 4 is on the same pin through a resistor divider
 * and shares nothing with it but the pin, which makes it the one instrument that
 * can contradict the comparator.
 *
 * The contradiction is allowed in ONE direction.  A measured input below this
 * threshold vetoes a CHRDET that says yes; a measurement is never allowed to
 * veto a CHRDET that says no.  The asymmetry is deliberate: if these divider
 * constants are ever wrong the failure is a charger that reads low, and under a
 * symmetric rule that would refuse to charge a board that can -- trading a
 * cosmetic bug for a real one.  Vetoing in one direction can only ever cost a
 * charge that was already not happening.
 *
 * 3000 mV sits in a gap with nothing in it.  An open pin reads near zero; the
 * feeblest supply that could hold this board up is a USB port at 4.4 V, and the
 * VCDT comparator itself would have dropped out long before either.
 *
 *
 * ══ AND A SECOND, HIGHER BAR, FOR THE CASE WHERE THE PIN IS NEVER OPEN ══
 *
 * The pin is only open when nothing is driving it, and on this board something
 * always is.  j36_mt6592_usb_phy closes a switch from VBAT onto the OTG port's 5 V
 * at probe and leaves it closed for the whole uptime, and CHRIN is on that net.
 * Pull the charger and the pin does not fall to zero, it falls to whatever this
 * board is putting there -- which is far above 3000 mV, so the absent threshold
 * never fires, CHRDET stays honestly high, and the cable appears to be in until
 * the board is switched off.  That is the whole of "it says charging all the time,
 * even if it's unplugged".
 *
 * What our own supply CANNOT do is exceed the pack it is fed from.  So while
 * DRVVBUS is asserted the bar becomes the pack plus a margin instead of a fixed
 * 3000 mV.  The two populations do not overlap: a charger is at least 4.4 V by
 * specification and in practice 4.8 to 5.2, while the pack is at most 4.3 V
 * because that is the over-voltage cutoff this driver programs into CHR_CON6 and
 * 4.2 V is the CV target it regulates to.  The margin therefore has nothing to
 * separate -- it only has to swallow the fact that VCHR and BATSNS reach the ADC
 * through different dividers, so a systematic offset between the two channels
 * cannot tip the comparison -- and, as the next block explains, the swing the
 * charge path itself puts on the pin, which is the larger of the two and is what
 * the margin was originally sized too small for.
 *
 * IF THIS BOARD'S 5 V IS A TRUE BOOST RATHER THAN A SWITCH the test cannot see the
 * difference, because both read about 5 V, and the answer is then the USB driver's
 * vbus=-1: it stands the port down for J36_VBUS_FALL_MS and measures instead of
 * assuming, which is the one arrangement that works on a net with two possible
 * owners.  Which board this is takes one dmesg and no meter -- the charging: line
 * prints VCHR and VBAT side by side on both paths, and with the cable out and the
 * port up they either sit together (a switch, and the bar below has already fixed
 * it) or a volt apart (a boost, and vbus=-1 is the lever).
 */
#define J36_VCHR_ABSENT_MV		3000

/*
 * ══ WHAT THE BOARD ACTUALLY MEASURED, AND WHY 300 mV WAS A RELAY ══
 *
 * The paragraph above asked the board a question and the board answered it.  With
 * the cable out and the port up, the charging: line reads
 *
 *     VCHR 3412 mV ... VBAT 3353 mV        VCHR 3435 mV ... VBAT 3384 mV
 *
 * and with a charger in
 *
 *     VCHR 4894 ... VBAT 3571              VCHR 4978 ... VBAT 3584
 *
 * So it is a SWITCH, not a boost -- the two populations are a volt and a half
 * apart -- and the mechanism was right.  The number was not.  300 mV is smaller
 * than the swing the veto's own actuator puts on the pin, and that made the test
 * into an oscillator: hold the charger off and the sink comes off the net, VCHR
 * rises by about a third of a volt and clears bat+300, so the charger is armed;
 * arm it and the CSDAC pulls the same third of a volt back out, so VCHR falls
 * under bat+300 and the charger is held off again.  One poll each way, 112 flips
 * in the log, and every flip a plug edge -- which forgets three median rings,
 * re-runs BC1.2 and, on the port, reads as an over-current and a VBUS_ERROR.
 * The hub never got two consecutive seconds of a rail to start into.
 *
 * A LOOP CANNOT BE FIXED BY A LARGER MARGIN ON THE SAME COMPARISON, because both
 * of its states are legitimate readings of the same net.  It is fixed by moving
 * the bar out of the actuator's reach entirely: a CHARGER-CLASS bar, above
 * anything a pack-derived rail can reach and below anything a charger sags to.
 * The pack tops out at the 4.2 V CV target and the 4.3 V over-voltage cutoff
 * this driver programs; USB says 4.4 V at the far end of a bad cable and the one
 * in this log holds 4.89 V while sinking 1.4 A.  4400 to 4600 is that gap, and
 * the CSDAC's third of a volt no longer reaches across it from either side.
 *
 * The pack term is kept, clamped into that window, so a cell far from full does
 * not have to be trusted to be low -- it only ever raises the bar, never lowers
 * it below the charger class.
 */
#define J36_VCHR_OVER_VBAT_MV		800
#define J36_VCHR_CHARGER_MIN_MV		4400
#define J36_VCHR_CHARGER_MAX_MV		4600
/* Asymmetric on purpose: added to the bar only while the veto is already holding,
 * so leaving it takes more than entering it did.  See the poll. */
#define J36_VCHR_VETO_HYST_MV		200

/*
 * And a debounce on the ARM, which is the thing with teeth.  The bar above should
 * make this unreachable; it is here because the failure it prevents is a port
 * that browns out once a second, and the cost of preventing it is that a genuine
 * cable starts charging five seconds late.  Asymmetric, in the direction that
 * protects the port: the path comes DOWN on the first poll that asks for it and
 * only goes back UP after this many consecutive polls have all seen a real
 * charger on the pin.
 */
#define J36_CHR_HOLDOFF_POLLS		5u

/* Five, from stock, and a median rather than a mean: the only failure this ADC
 * actually shows is a single bad conversion, which a median rejects completely
 * and a mean spreads over five. */
#define J36_ADC_MEDIAN			5

/* ── the linear charger ──────────────────────────────────────────────────────
 *
 * CHR_CONn lives at offset n*2.  Only the registers this driver writes are named;
 * the bit names are the stock kernel's own accessor names (upmu_set_rg_*).
 */
/*
 * ══ CONTROL AND STATUS SHARE A WORD, AND THAT COST THE UNPLUG ══
 *
 * CHR_CON0 and CHR_CON2 are not control registers with a status register beside
 * them.  Each holds a couple of writable RG_ bits interleaved with the charger
 * FSM's read-only RGS_ comparators, and pwrap has no bitwise write -- the
 * smallest thing it can put on the bus is the whole sixteen-bit word.  So a
 * read-modify-write of "clear VCDT_HV_EN" necessarily carries CHRDET, both VCDT
 * detects and LDO_DET back down with it, at whatever value they happened to be
 * read at.
 *
 * That is how the DC inlet came to have no unplug.  Plug in, CHRDET rises
 * honestly, and the arm pass a second later reads CHR_CON0 with bit 5 set and
 * writes bit 5 set.  From then on the bit is a value this driver keeps
 * reasserting once a second rather than a comparator, so pulling the cable
 * changes nothing it can see: the charger stays armed, the watchdog stays
 * kicked, and the gauge reports a supply that is not there.  Only the first edge
 * was ever real, which is exactly the shape of "it detects the cable going in
 * and never the cable coming out".
 *
 * The fix is a read-only mask per register, applied in the two write paths
 * rather than at the call sites, because there is no call site that wants this
 * and a rule enforced in one place cannot be forgotten in the next one.
 */
#define J36_CHR_CON0			0x0000
#define J36_CHR_CON0_VCDT_HV_EN		BIT(0)
#define J36_CHR_CON0_LDO_DET		BIT(1)	/* RO: the input LDO is up */
#define J36_CHR_CON0_CSDAC_EN		BIT(3)
#define J36_CHR_CON0_CHR_EN		BIT(4)
#define J36_CHR_CON0_CHRDET		BIT(5)	/* RO: live comparator on CHRIN */
#define J36_CHR_CON0_VCDT_LV_DET	BIT(6)	/* RO: input above the LV vth */
#define J36_CHR_CON0_VCDT_HV_DET	BIT(7)	/* RO: input above the HV vth */
#define J36_CHR_CON0_RO			(J36_CHR_CON0_LDO_DET | \
					 J36_CHR_CON0_CHRDET | \
					 J36_CHR_CON0_VCDT_LV_DET | \
					 J36_CHR_CON0_VCDT_HV_DET)
#define J36_CHR_CON1			0x0002
#define J36_CHR_CON1_VCDT_HV_VTH_MASK	(0xf << 4)
#define J36_CHR_CON1_VCDT_HV_VTH_6000MV	(9 << 4)
#define J36_CHR_CON2			0x0004
#define J36_CHR_CON2_VBAT_CV_EN		BIT(1)
#define J36_CHR_CON2_CS_EN		BIT(3)
/*
 * RGS_CS_DET, the charge-current-source comparator.  Read-only status, and read
 * ONLY for the diagnostic line -- never as the answer to "is it charging".  See
 * j36_charging_line() for why a snapshot of it is worth so little.
 */
#define J36_CHR_CON2_CS_DET		BIT(5)
#define J36_CHR_CON2_VBAT_CV_DET	BIT(6)	/* RO: node at the CV setpoint */
#define J36_CHR_CON2_VBAT_CC_DET	BIT(7)	/* RO: node above the CC vth */
#define J36_CHR_CON2_RO			(J36_CHR_CON2_CS_DET | \
					 J36_CHR_CON2_VBAT_CV_DET | \
					 J36_CHR_CON2_VBAT_CC_DET)
/*
 * CHR_CON3[4:0] indexes stock's CV table.  Code 0 is 4200 mV.  The register
 * POWERS ON AT 29, which is 4162 mV -- twenty-one millivolts below this pack's
 * measured 4183 -- and a CV loop asked to regulate to a voltage the node has
 * already passed does nothing at all, because a charger cannot sink.  That one
 * unwritten register was the whole of "it never charges".
 */
#define J36_CHR_CON3			0x0006
#define J36_CHR_CON3_CV_MASK		0x001f
#define J36_CHR_CON3_CV_4200MV		0
/*
 * CS_VTH sets how hard the CSDAC drives VBAT, and VBAT is VSYS here: with no cell
 * to clamp the node, raising this drove it into OVP and latched the PMIC off.
 * Measured, on this board.  0xc is ~450 mA and is the step stock LK uses.
 */
#define J36_CHR_CON4			0x0008
#define J36_CHR_CON4_CS_VTH_MASK	0x000f
#define J36_CHR_CON4_CS_VTH_DEFAULT	0x000c
/* The comparator that stops the charger if the node runs away, which on a board
 * where VBAT is VSYS is the only thing between a stuck CSDAC and the rail. */
#define J36_CHR_CON6			0x000c
#define J36_CHR_CON6_VBAT_OV_EN		BIT(0)
#define J36_CHR_CON6_VBAT_OV_VTH_MASK	(0x7 << 1)
#define J36_CHR_CON6_VBAT_OV_VTH_4300MV	(0x1 << 1)
/* BATON is the battery-detect comparator.  It decides nothing here -- presence
 * stays undecidable on this board -- but stock arms it in charging_hw_init ahead
 * of CHR_EN and the charger's state machine is documented against that. */
#define J36_CHR_CON7			0x000e
#define J36_CHR_CON7_BATON_EN		BIT(0)
#define J36_CHR_CON7_BATON_HT_EN	BIT(1)
/* The charger watchdog.  Armed if and only if charging, in all three stock paths,
 * with no exception -- and its EXPIRY, not its arming, is what took VBAT down on
 * a cell-less board: the preloader arms it and nothing in a naive port kicks it.
 * TD code 0 is the 4 s window. */
#define J36_CHR_CON13			0x001a
#define J36_CHR_CON13_CHRWDT_TD_MASK	0x000f
#define J36_CHR_CON13_CHRWDT_TD_4S	0x0000
#define J36_CHR_CON13_CHRWDT_EN		BIT(4)
#define J36_CHR_CON13_CHRWDT_WR		BIT(8)
#define J36_CHR_CON15			0x001e
#define J36_CHR_CON15_CHRWDT_INT_EN	BIT(0)
#define J36_CHR_CON15_CHRWDT_FLAG_WR	BIT(1)
#define J36_CHR_CON15_CHRWDT_OUT	BIT(2)	/* RO: 1 = it has already expired */
#define J36_CHR_CON15_RO		J36_CHR_CON15_CHRWDT_OUT
/*
 * USBDL is a HARDWARE charging mode, and it is why a board that read back every
 * register as intended still would not charge.  The preloader's pl_charging(1) is
 * hw_set_cc(450) then USBDL_SET = 1, and from there the PMIC runs the charge on
 * its own state machine with its own current setting and its own watchdog that
 * nothing in this kernel kicks.  Software CHR_EN, CSDAC_EN, HWCV_EN and the CV
 * target are the path it displaces, not the path it obeys.  Every vendor
 * charging_hw_init() opens by force-leaving it; the preloader's own exit clears
 * SET and then pulses RST, which is the order used here -- dropping the request
 * before releasing the latch cannot re-arm behind the reset.
 *
 * UVLO_VTHL is in the same register: below the threshold the PMIC latches off,
 * and VBAT is VSYS here, so a dip is a power cut that presents to an operator as
 * a spontaneous restart.  0 is the widest dip it will ride.
 */
#define J36_CHR_CON16			0x0020
#define J36_CHR_CON16_UVLO_VTHL_MASK	0x0003
#define J36_CHR_CON16_UVLO_VTHL_LOWEST	0x0000
#define J36_CHR_CON16_USBDL_RST		BIT(2)
#define J36_CHR_CON16_USBDL_SET		BIT(3)
#define J36_CHR_CON10			0x0014
#define J36_CHR_CON10_PCHR_FLAG_EN	BIT(4)
#define J36_CHR_CON20			0x0028
#define J36_CHR_CON20_CSDAC_RAMP_MASK	0x0077
#define J36_CHR_CON20_CSDAC_STP_INC_1	0x0001
#define J36_CHR_CON20_CSDAC_STP_DEC_2	0x0020
#define J36_CHR_CON21			0x002a
#define J36_CHR_CON21_CSDAC_RAMP_MASK	0x0077
#define J36_CHR_CON21_CSDAC_DLY_4	0x0004
#define J36_CHR_CON21_CSDAC_STP_1	0x0010
#define J36_CHR_CON22			0x002c
#define J36_CHR_CON22_LOW_ICH_DB_MASK	0x003f
#define J36_CHR_CON22_LOW_ICH_DB_DEFAULT 0x0001
#define J36_CHR_CON23			0x002e
#define J36_CHR_CON23_VCDT_MODE		BIT(1)
#define J36_CHR_CON23_CSDAC_MODE	BIT(2)
#define J36_CHR_CON23_HWCV_EN		BIT(6)
#define J36_CHR_CON23_ULC_DET_EN	BIT(7)

/* ── BC1.2 ───────────────────────────────────────────────────────────────────
 *
 * THE BATTERY-CHARGING COMPARATOR IS IN THE PMIC, NOT IN THE USB PHY.  On MT6592
 * the D+/D- source, sink, reference and comparator are these two registers behind
 * pwrap, and the only USB-side involvement is one mux bit.  Classifying a cable
 * therefore needs no USB stack, no controller and no gadget.
 *
 * The 2-bit fields take 0/1/2 as distinct settings and not as a bitmask, so they
 * are written as shifted values under a mask rather than OR'd bits.
 */
#define J36_CHR_CON18			0x0024
#define J36_CHR_CON18_BB_CTRL		BIT(0)
#define J36_CHR_CON18_RST		BIT(1)
#define J36_CHR_CON18_VSRC_EN_MASK	(0x3 << 2)
#define J36_CHR_CON18_VSRC_EN_SHIFT	2
#define J36_CHR_CON18_CMP_OUT		BIT(7)	/* RGS_, read-only */
#define J36_CHR_CON19			0x0026
#define J36_CHR_CON19_VREF_VTH_MASK	(0x3 << 0)
#define J36_CHR_CON19_VREF_VTH_SHIFT	0
#define J36_CHR_CON19_CMP_EN_MASK	(0x3 << 2)
#define J36_CHR_CON19_CMP_EN_SHIFT	2
#define J36_CHR_CON19_IPD_EN_MASK	(0x3 << 4)
#define J36_CHR_CON19_IPD_EN_SHIFT	4
#define J36_CHR_CON19_IPU_EN_MASK	(0x3 << 6)
#define J36_CHR_CON19_IPU_EN_SHIFT	6
#define J36_CHR_CON19_BIAS_EN		BIT(8)

/* Dwells, from stock's hw_bc11_* helpers.  660 ms end to end. */
#define J36_BC11_DWELL_INIT_MS		100
#define J36_BC11_DWELL_DCD_MS		400
#define J36_BC11_DWELL_STEP_MS		80

/* What each verdict allows the port to draw. */
#define J36_BC11_LIMIT_SDP_MA		500
#define J36_BC11_LIMIT_CDP_MA		1500
#define J36_BC11_LIMIT_DCP_MA		1500
#define J36_BC11_LIMIT_NONSTD_MA	500
#define J36_BC11_LIMIT_APPLE_0_5A_MA	500
#define J36_BC11_LIMIT_APPLE_1_0A_MA	1000
#define J36_BC11_LIMIT_APPLE_2_1A_MA	2100

/* ── RTC, where power-off lives on this family ───────────────────────────────
 *
 * Three things gate a power-off and a naive port has one of them.  The RTC is on
 * a 32 kHz domain behind pwrap, so a write is not a write until the bridge
 * retires it (WRTGR, then poll BBPU's CBUSY).  The write interface has to be
 * unlocked with both halves of the key or EVERY RTC WRITE IS DISCARDED, which is
 * what "power off did not latch" was actually reporting.  And BBPU must be
 * written 0x4309, not 0x4300 -- the low bits are the command.
 */
#define J36_RTC_BBPU			0x8000
#define J36_RTC_BBPU_KEY		(0x43 << 8)
#define J36_RTC_BBPU_PWREN		BIT(0)
#define J36_RTC_BBPU_PWRBB		BIT(2)
#define J36_RTC_BBPU_AUTO		BIT(3)
#define J36_RTC_RUNNING			(J36_RTC_BBPU_PWREN | J36_RTC_BBPU_PWRBB | J36_RTC_BBPU_AUTO)
#define J36_RTC_BBPU_CBUSY		BIT(6)
#define J36_RTC_PDN1			0x802c
#define J36_RTC_PDN1_32K_USERS		GENMASK(12, 8)
#define J36_RTC_SPAR0			0x8030
#define J36_RTC_SPAR0_XTAL		BIT(6)
#define J36_RTC_CON			0x803e
#define J36_RTC_CON_F32KOB		BIT(5)
#define J36_RTC_WRTGR			0x803c
#define J36_RTC_PROT			0x8036
#define J36_RTC_PROT_KEY1		0x586a
#define J36_RTC_PROT_KEY2		0x9136
#define J36_RTC_AL_DOM             0x801e
#define J36_RTC_LOCALE_MASK        0xff00
#define J36_RTC_LOCALE_TAG         0xa0
#define J36_RTC_AL_HOU			0x801c
#define J36_RTC_FG_SOC_MASK		0xff00
#define J36_RTC_FG_SOC_SHIFT		8
/* Stock's CBUSY loop is unbounded; retiring one RTC write costs a few 32 kHz
 * ticks, and a wedged pwrap must not take the shutdown with it. */
#define J36_RTC_CBUSY_TRIES		4000

/* ── the two SoC windows this driver borrows ─────────────────────────────────
 *
 * PDN_CLR clears power-down bits, i.e. turns clocks ON, and the gate is
 * deliberately never restored: PDN0 is one register shared by every peripheral on
 * that bus, and this driver does not know which of the bits it turned on were
 * already on.  The USB PHY driver makes exactly the same write and says the same
 * thing about it.
 *
 * The GPIO offsets match j36_mt6592_usb_phy's. The PMIC driver reads the OTG
 * VBUS pad and drives the charge LEDs and the stock power-off pads.
 */
#define J36_PERI_PDN0_CLR		0x0010
#define J36_PERI_PDN0_STA		0x0018
#define J36_PERI_PDN0_ALL		0xffffffff

#define J36_PHY_R1A			0x1a
#define J36_PHY_R1A_GPIO_CTL		0x80	/* rg_usb20_gpio_ctl == BC11_SW_EN */

#define J36_GPIO_DIR			0x0000
#define J36_GPIO_DOUT			0x0400
#define J36_GPIO_MODE			0x0600
#define J36_GPIO_BANK_STRIDE		0x0010
#define J36_GPIO_PINS_PER_BANK		16
#define J36_GPIO_PINS_PER_MODE_REG	5
#define J36_GPIO_MODE_FIELD_BITS	3
#define J36_GPIO_MODE_MASK		GENMASK(2, 0)
#define J36_GPIO_MODE_GPIO		0
#define J36_GPIO_PIN_MAX		0xa8

/* ── gauge constants ─────────────────────────────────────────────────────────
 *
 * Stock's, from battery_common.c and battery_meter.c, with stock's names.
 */
#define J36_V_0PERCENT_TRACKING_MV	3450
#define J36_CHARGING_FULL_CURRENT_MA	150
#define J36_V_CC2TOPOFF_MV		4050
#define J36_RECHARGING_MV		4110
#define J36_FULL_CHECK_TIMES		6
#define J36_SOC_SLEW_INTERVAL_US	30000000	/* one percent per 30 s */
#define J36_SOC_CAR_GRACE_US		10000000
#define J36_BATT_CAPACITY_MAH		3000
#define J36_BATT_NOMINAL_MV		3700
#define J36_HW_OCV_MIN_MV		2500
#define J36_HW_OCV_MAX_MV		4500
#define J36_POLL_MS_DEFAULT		1000
#define J36_POLL_MS_MIN			200
#define J36_POLL_MS_MAX			10000

/* mA*us per percent of this pack: 3000 mAh * 3600 s * 1e6 us/s / 100 percent. */
#define J36_SOC_CAR_PER_PCT		((s64)36000000 * (s64)J36_BATT_CAPACITY_MAH)

/* Stock's CV table, indexed by CHR_CON3[4:0].  Kept whole so a code read out of
 * the register can be reported in millivolts, which is the only way a wrong
 * setpoint is visible at all. */
static const u16 j36_cv_mv[32] = {
	4200, 4212, 4225, 4237, 4250, 4262, 4275, 4300,
	4325, 4350, 4375, 4400, 4425, 4162, 4175, 2200,
	4050, 4100, 4125, 3775, 3800, 3850, 3900, 4000,
	4050, 4100, 4125, 4137, 4150, 4162, 4175, 4187,
};

/* CS_VTH, descending, so the first entry at or under the port's limit is the
 * code to write.  The stock Android charging policy requests up to 1500 mA for
 * classified high-current sources. The PMIC table itself ends at 1600 mA. */
static const u16 j36_cs_vth_ma[16] = {
	1600, 1500, 1400, 1300, 1200, 1100, 1000, 900,
	 800,  700,  650,  550,  450,  300,  200,  70,
};
#define J36_CS_VTH_CAP_MA		1500

/* ── the running state ───────────────────────────────────────────────────────
 *
 * The source lock serializes the poll with MUSB charger detection. Other
 * worker-owned state is private to the poll. `pub' is what get_property
 * serves and is the only thing the lock is really for; the lock is also taken
 * per PWRAP transaction, because WACS2 is one channel and the power-off path is
 * allowed to interleave with a poll but not with a half-finished transaction.
 */
struct j36_ring {
	int v[J36_ADC_MEDIAN];
	unsigned int n;
	unsigned int pos;
	int median;
	bool valid;
};

enum j36_source_kind {
	J36_SOURCE_UNKNOWN,
	J36_SOURCE_BATTERY,
	J36_SOURCE_EXTERNAL,
	J36_SOURCE_DC,
	J36_SOURCE_OTG,
	J36_SOURCE_USB_DATA,
};

struct j36_pub {
	enum j36_source_kind source;
	int status;		/* POWER_SUPPLY_STATUS_* */
	int usb_type;		/* POWER_SUPPLY_USB_TYPE_* */
	int online;		/* 0/1 */
	int capacity;		/* percent, -1 when nothing is established yet */
	int voltage_uv;		/* BATSNS, i.e. the system node */
	int ocv_uv;		/* IR-corrected, -1 when unknown */
	int current_ua;		/* signed, positive into the cell */
	bool current_valid;
	int charger_uv;		/* VCHR, -1 when no cable */
	int cv_uv;		/* the CV setpoint read back, -1 when unknown */
	int input_limit_ua;	/* what BC1.2 says the PORT allows */
	int charge_step_ua;	/* what the CHARGER is set to, read back */
};

struct j36_pmic {
	struct device *dev;
	void __iomem *pwrap;
	void __iomem *pericfg;	/* optional: the PERI clock gate */
	void __iomem *usbphy;	/* optional: the BC1.2 mux bit */
	void __iomem *gpio;	/* optional: reading the OTG port's DRVVBUS pad */
	int vbus_pin;		/* < 0 when the tree did not say */
	u32 charge_led_pads[3];
	bool charge_led_available;
	int charge_led_color;

	spinlock_t lock;
	struct delayed_work poll_work;
	struct delayed_work power_off_work;
	bool shutting_down;
	enum { CUT_IDLE, CUT_STAGED, CUT_SENT } power_cut;
	bool park_gpio37;
	bool deadline_reported;
	unsigned int cut_errors;
	unsigned int cut_polls;
	struct notifier_block reboot_notifier;
	unsigned int poll_ms;

	struct power_supply *battery;
	struct power_supply *usb;

	/* worker-owned: AUXADC */
	bool adc_vbuf_on;
	struct j36_ring batsns;	/* raw counts */
	struct j36_ring vchr;	/* raw counts */
	struct j36_ring delta;	/* signed counts, ISENSE - BATSNS */

	/* Plug edge and classifier, serialized by j36_source_lock. */
	int online;		/* -1 before the first poll */
	int bc11_type;
	int bc11_limit_ma;	/* what the PORT licenses, from BC1.2 */
	int charge_step_ma;	/* what CHR_CON4 is really set to; -1 unread */
	u32 input_step_code;	/* adaptive CS_VTH, bounded by source classification */
	unsigned int input_good_polls;
	bool bc11_done;
	bool bc11_io_error;
	bool otg_source;
	bool otg_data;
	bool otg_vbus_known;
	unsigned long otg_vbus_sample;
	bool charger_handoff;
	bool charger_reset_pending;
	bool charger_active;
	bool charger_state_known;
	bool vbus_warned;	/* the DRVVBUS line in j36_charger_online() is said
				 * once per run of the state that provokes it, and
				 * chrin_shared picks which line that is */
	bool vchr_vetoed;	/* CHRDET says a cable and the ADC says otherwise;
				 * held so the line is one per run of the state */
	bool chr_held_off;	/* the charge path is disabled because the only
				 * thing on CHRIN is this board's own DRVVBUS;
				 * held so the line is one per run of the state */
	unsigned int chr_holdoff_run;	/* consecutive polls disagreeing with
					 * chr_held_off; see J36_CHR_HOLDOFF_POLLS */
	unsigned int poll_kicks;	/* rate-limits j36_charging_line() */

	/* When an operator's CV write stops the re-arm stamping 4200 back over
	 * it.  Written from the sysfs path, read from the worker; a torn read of
	 * a ktime_t on a 32-bit machine costs at worst one extra held or unheld
	 * poll, which is why this is not worth the lock. */
	ktime_t cv_hold;

	/* worker-owned: the gauge */
	int hw_ocv_mv;		/* -1 when the latch was unreadable */
	bool hw_ocv_done;
	int soc_dep;		/* depletion, 0..100; -1 until seeded */
	int rtc_soc;		/* last verified RTC fuel-gauge spare value */
	bool rtc_soc_loaded;
	ktime_t soc_slew;
	int soc_car_base;	/* -1 when no charge run is live */
	s64 soc_car;		/* mA*us accumulated in this run */
	ktime_t soc_car_time;
	ktime_t soc_charge_time;
	unsigned int full_count;
	unsigned int recharge_count;	/* consecutive samples under the recharge line */
	bool topoff_seen;
	bool charge_full;

	/* published */
	struct j36_pub pub;
};

static int j36_rtc_soc_read(struct j36_pmic *p);
static int j36_rtc_soc_save(struct j36_pmic *p, int pct);

/* ══════════════════════════════════════════════════════════════════════════
 * PWRAP TRANSPORT
 * ══════════════════════════════════════════════════════════════════════════ */

/*
 * One WACS2 transaction.  Caller holds the lock; nothing in here sleeps, which is
 * what makes a spinlock the right primitive and what makes this callable from the
 * power-off path.
 *
 * The stale-WFVLDCLR recovery at the top is mandatory and not defensive: a
 * transaction abandoned by anyone -- the LK, a previous probe, a driver unbound
 * mid-read -- leaves the state machine holding a result nobody collected, and it
 * will not accept a command until that result is cleared.
 */
static int j36_pwrap_xfer_locked(struct j36_pmic *p, bool write, u32 adr,
				 u32 wdata, u32 *rdata)
{
	unsigned int i;
	u32 value;

	if (adr & ~0xffffu || wdata & ~0xffffu)
		return -EINVAL;
	if (!write && !rdata)
		return -EINVAL;

	value = readl(p->pwrap + J36_PWRAP_WACS2_RDATA);
	if (((value >> J36_PWRAP_STATE_SHIFT) & J36_PWRAP_STATE_MASK) ==
	    J36_PWRAP_FSM_WFVLDCLR)
		writel(1, p->pwrap + J36_PWRAP_WACS2_VLDCLR);

	for (i = 0; i < J36_PWRAP_POLL_LIMIT; ++i) {
		value = readl(p->pwrap + J36_PWRAP_WACS2_RDATA);
		if (((value >> J36_PWRAP_STATE_SHIFT) & J36_PWRAP_STATE_MASK) ==
		    J36_PWRAP_FSM_IDLE)
			break;
		cpu_relax();
	}
	if (i == J36_PWRAP_POLL_LIMIT)
		return -ETIMEDOUT;

	writel(((u32)write << 31) | ((adr >> 1) << 16) | wdata,
	       p->pwrap + J36_PWRAP_WACS2_CMD);
	if (write)
		return 0;

	for (i = 0; i < J36_PWRAP_POLL_LIMIT; ++i) {
		value = readl(p->pwrap + J36_PWRAP_WACS2_RDATA);
		if (((value >> J36_PWRAP_STATE_SHIFT) & J36_PWRAP_STATE_MASK) ==
		    J36_PWRAP_FSM_WFVLDCLR) {
			*rdata = value & 0xffff;
			writel(1, p->pwrap + J36_PWRAP_WACS2_VLDCLR);
			return 0;
		}
		cpu_relax();
	}
	return -ETIMEDOUT;
}

static int j36_pmic_read(struct j36_pmic *p, u32 adr, u32 *rdata)
{
	unsigned long flags;
	int ret;

	spin_lock_irqsave(&p->lock, flags);
	ret = j36_pwrap_xfer_locked(p, false, adr, 0, rdata);
	spin_unlock_irqrestore(&p->lock, flags);
	return ret;
}

/*
 * The bits of a register that the charger FSM owns and this driver may only
 * read.  Zero for every register not listed, so the masking below is free for
 * the ones that are pure control.
 *
 * This is not defensive tidiness.  Writing a comparator back is not ignored on
 * this PMIC -- it holds, and a held CHRDET is a cable that can be plugged in and
 * never unplugged.  See the block comment at J36_CHR_CON0.
 */
static u32 j36_pmic_ro_bits(u32 adr)
{
	switch (adr) {
	case J36_CHR_CON0:
		return J36_CHR_CON0_RO;
	case J36_CHR_CON2:
		return J36_CHR_CON2_RO;
	case J36_CHR_CON15:
		return J36_CHR_CON15_RO;
	default:
		return 0;
	}
}

static int j36_pmic_write(struct j36_pmic *p, u32 adr, u32 wdata)
{
	unsigned long flags;
	int ret;

	wdata &= ~j36_pmic_ro_bits(adr);

	spin_lock_irqsave(&p->lock, flags);
	ret = j36_pwrap_xfer_locked(p, true, adr, wdata, NULL);
	spin_unlock_irqrestore(&p->lock, flags);
	return ret;
}

/*
 * Read-modify-write under one lock, so nothing can slip a write in between.
 * Returns 1 if the register actually changed, 0 if it already held the value,
 * negative on a transport failure -- the distinction matters for the log lines
 * that are only worth printing when a bit really moved.
 */
static int j36_pmic_update(struct j36_pmic *p, u32 adr, u32 clr, u32 set)
{
	unsigned long flags;
	u32 old, new, ro = j36_pmic_ro_bits(adr);
	int ret;

	spin_lock_irqsave(&p->lock, flags);
	ret = j36_pwrap_xfer_locked(p, false, adr, 0, &old);
	if (ret)
		goto out;
	new = ((old & ~(clr | set)) | set) & ~ro;
	/*
	 * Compared against the writable half of what was read, not against the
	 * whole word.  A plain `new == old' would differ on every pass the moment
	 * a comparator was set -- turning the skip into a write every second, and
	 * turning this function's 1/0 return into a permanent "something moved"
	 * for the log lines that key on it.
	 */
	if (new == (old & ~ro)) {
		ret = 0;
		goto out;
	}
	ret = j36_pwrap_xfer_locked(p, true, adr, new, NULL);
	if (!ret)
		ret = 1;
out:
	spin_unlock_irqrestore(&p->lock, flags);
	return ret;
}

/* A field write: clear the mask, set the shifted value.  The BC1.2 registers are
 * full of 2-bit fields that take 0/1/2 as settings rather than as bits. */
static int j36_pmic_field(struct j36_pmic *p, u32 adr, u32 mask, u32 shift, u32 val)
{
	return j36_pmic_update(p, adr, mask, (val << shift) & mask);
}

/*
 * ══════════════════════════════════════════════════════════════════════════
 * THE ONE DOOR ONTO PWRAP, and why it is a door rather than a second key.
 * ══════════════════════════════════════════════════════════════════════════
 *
 * j36_mt6592_wifi needs the four MT6323 connectivity rails -- VCN_1V8, VCN28 and
 * the two halves of VCN33 -- and they are behind the same WACS2 bridge this
 * driver reads the gauge through.  WACS2 is ONE state machine with ONE result
 * register: a transaction is a write to CMD followed by a poll of RDATA followed
 * by a write to VLDCLR, and there is nothing in the hardware that keeps two
 * drivers' transactions apart.  Two modules each holding their own spinlock over
 * their own ioremap of the same window is not two locks, it is no lock -- one
 * would collect the other's result, clear the valid flag under it, and both would
 * report a plausible wrong number.  On a gauge that is a wrong percentage; on a
 * rail it is a regulator enable that silently did not happen.
 *
 * So the WiFi driver does not map pwrap at all.  It calls this, which runs on the
 * same spinlock as every other transaction here.
 *
 * A singleton, and honestly so: there is one MT6592 die, one MT6323 companion and
 * one bridge between them, and a second instance of this driver would be a device
 * tree describing a board that does not exist.  The pointer is published at the
 * end of probe (so a caller cannot catch a half-built state) and cleared by a
 * devm action on the way out.
 *
 * The load-order consequence is deliberate and is the good kind: j36_mt6592_wifi
 * links against this symbol, so insmod REFUSES it outright if this module is not
 * loaded, in a log line naming the missing symbol.  The alternative -- an
 * optional lookup that degrades -- would boot a radio whose transmit PA supply
 * was never raised and leave it to be diagnosed as an RF fault.
 */
static struct j36_pmic *j36_pmic_singleton;
static DEFINE_MUTEX(j36_source_lock);

/**
 * j36_pmic_pwrap_update() - read-modify-write one MT6323 register
 * @adr: the PMIC-side register address (16 bit)
 * @clr: bits to clear
 * @set: bits to set
 *
 * Returns 1 if the register changed, 0 if it already held that value, -ENODEV if
 * the PMIC driver is not bound, and a negative transport error otherwise.
 */
int j36_pmic_pwrap_update(u32 adr, u32 clr, u32 set)
{
	struct j36_pmic *p = READ_ONCE(j36_pmic_singleton);

	if (!p)
		return -ENODEV;
	return j36_pmic_update(p, adr, clr, set);
}
EXPORT_SYMBOL_GPL(j36_pmic_pwrap_update);

/**
 * j36_pmic_pwrap_read() - read one MT6323 register
 * @adr: the PMIC-side register address (16 bit)
 * @rdata: where the 16-bit value lands
 *
 * Returns 0, -ENODEV if the PMIC driver is not bound, or a transport error.
 */
int j36_pmic_pwrap_read(u32 adr, u32 *rdata)
{
	struct j36_pmic *p = READ_ONCE(j36_pmic_singleton);

	if (!p)
		return -ENODEV;
	return j36_pmic_read(p, adr, rdata);
}
EXPORT_SYMBOL_GPL(j36_pmic_pwrap_read);

/* Preserve full-register writes, including write-only SET/CLR aliases,
 * while sharing the same WACS2 lock as the charger, RTC and Wi-Fi. */
int j36_pmic_pwrap_write(u32 adr, u32 value)
{
	struct j36_pmic *p = READ_ONCE(j36_pmic_singleton);

	if (!p)
		return -ENODEV;
	return j36_pmic_write(p, adr, value);
}
EXPORT_SYMBOL_GPL(j36_pmic_pwrap_write);

/* INIT_DONE in the RDATA word.  Everything here is a no-op until it is set: the
 * bridge is brought up by the LK and this driver never initialises it. */
static bool j36_pwrap_up(struct j36_pmic *p)
{
	return !!(readl(p->pwrap + J36_PWRAP_WACS2_RDATA) & J36_PWRAP_INIT_DONE);
}

/* ══════════════════════════════════════════════════════════════════════════
 * COUNTS TO ENGINEERING UNITS
 * ══════════════════════════════════════════════════════════════════════════
 *
 * All three widen to 64-bit where MVII uses 32.  That is the one arithmetic
 * departure in this port and it is not cosmetic: raw * 1800 * 369 overflows a u32
 * above ~6400 counts, and delta * 7200 * 1000 overflows an s32 above ~298 counts,
 * which is only ~950 mA, below the stock dedicated-charger setpoint.  The
 * values MVII actually sees stay inside both bounds, so this changes no result;
 * it removes a cliff the port had no reason to keep.
 */
static int j36_sense_mv(int raw)
{
	if (raw < 0)
		return -1;
	return (int)(((u32)raw * J36_ADC_FULL_SCALE_MV) >> J36_ADC_VALUE_BITS);
}

static int j36_vchr_mv(int raw)
{
	if (raw < 0)
		return -1;
	/* The divider is applied before the shift so the 9.46x multiply does not
	 * lose the low bits of a pin reading that is only ~450 counts at 5 V. */
	return (int)div_u64((u64)raw * J36_ADC_VCHR_FULL_SCALE_MV *
			    J36_VCHR_DIVIDER_NUM,
			    (u64)J36_VCHR_DIVIDER_DEN << J36_ADC_VALUE_BITS);
}

/* I = 1000 * delta_mV / R_SENSE_mOhm, with the counts-to-millivolts scale folded
 * in so the division happens once. */
static int j36_sense_ma(int delta_counts)
{
	s64 num = (s64)delta_counts * J36_ADC_FULL_SCALE_MV * 1000;

	return (int)div_s64(num, (s64)J36_R_SENSE_MOHM << J36_ADC_VALUE_BITS);
}

/* ══════════════════════════════════════════════════════════════════════════
 * THE MEDIAN RINGS
 * ══════════════════════════════════════════════════════════════════════════ */

static void j36_ring_forget(struct j36_ring *r)
{
	r->n = 0;
	r->pos = 0;
	r->median = -1;
	r->valid = false;
}

/* Publishes from the first sample rather than waiting for five: a median of one
 * is that one sample, and a status bar that says nothing for five seconds after a
 * plug event is worse than one that is briefly unfiltered. */
static void j36_ring_push(struct j36_ring *r, int v)
{
	int sorted[J36_ADC_MEDIAN];
	unsigned int i, j;

	r->v[r->pos] = v;
	r->pos = (r->pos + 1) % J36_ADC_MEDIAN;
	if (r->n < J36_ADC_MEDIAN)
		++r->n;

	for (i = 0; i < r->n; ++i)
		sorted[i] = r->v[i];
	for (i = 1; i < r->n; ++i) {
		const int key = sorted[i];

		j = i;
		while (j > 0 && sorted[j - 1] > key) {
			sorted[j] = sorted[j - 1];
			--j;
		}
		sorted[j] = key;
	}
	/* For an even n this takes the upper of the two middle values, which for
	 * counts is a rounding choice and nothing more. */
	r->median = sorted[r->n / 2];
	r->valid = true;
}

/* ══════════════════════════════════════════════════════════════════════════
 * THE AUXADC
 * ══════════════════════════════════════════════════════════════════════════ */

/* Stock requests a conversion by clearing and setting the channel bit
 * in AUXADC_CON, preserving all other request bits. */
static int j36_adc_convert(struct j36_pmic *p, u32 channel, u32 data_reg, int *out)
{
	unsigned int i;
	u32 v;
	int ret;

	if (!p->adc_vbuf_on) {
		ret = j36_pmic_update(p, J36_ADC_RQST0, 0, J36_ADC_RQST0_VBUF_EN);
		if (ret < 0)
			goto fail;
		p->adc_vbuf_on = true;
	}
	/* Re-read for both writes, matching the stock masked strobe. */
	ret = j36_pmic_update(p, J36_ADC_CON, BIT(channel), 0);
	if (ret < 0)
		goto fail;
	ret = j36_pmic_update(p, J36_ADC_CON, 0, BIT(channel));
	if (ret < 0)
		goto fail;

	/*
	 * usleep_range and not msleep: HZ is 100 on this build, so msleep(1) is
	 * 10-20 ms and a poll converts three channels.  READY is sticky -- it is
	 * still set from the previous conversion -- so this wait cannot be
	 * replaced by polling it, and the loop below only exists for the case
	 * where the latch has genuinely never been written.
	 */
	usleep_range(J36_ADC_SETTLE_US, J36_ADC_SETTLE_US * 2);

	for (i = 0; i < J36_ADC_POLL_LIMIT; ++i) {
		ret = j36_pmic_read(p, data_reg, &v);
		if (ret)
			goto fail;
		if (v & J36_ADC_READY) {
			*out = (int)(v & J36_ADC_VALUE_MASK);
			return 0;
		}
		usleep_range(J36_ADC_SETTLE_US, J36_ADC_SETTLE_US * 2);
	}
	ret = -ETIMEDOUT;

fail:
	p->adc_vbuf_on = false;
	return ret < 0 ? ret : -EIO;
}

/*
 * get_hw_ocv(): the wakeup VBAT latch, in millivolts.  Not a live channel --
 * there is no request bit for it and nothing to strobe.  One read, once.
 *
 * This is the whole fix for "it reads 99% while charging".  Every live channel on
 * this board measures VSYS, so with a cable in they all read the charger's
 * setpoint whatever the cell is doing.  This one was taken by the PMIC at wakeup,
 * before the pre-charger path was enabled, and it is the only number available
 * here that is about the cell.
 *
 * -1 means "no seed available" and never a number: seeding an integrator from a
 * bad reading is worse than not seeding it.
 */
static int j36_hw_ocv_read(struct j36_pmic *p)
{
	u32 v;
	int mv;

	if (j36_pmic_read(p, J36_ADC_HW_OCV_DATA, &v))
		return -1;
	/* Stock get_hw_ocv masks the value without testing the live ADC READY
	 * bit. The retained wake latch has a separate lifetime. Its voltage
	 * is range checked here and corroborated by the live gauge at seed. */

	/* r_val_temp is 4 here, the same x4 arm as channels 6 and 7, then stock's
	 * flat +8 mV trim. */
	mv = (int)(((v & J36_ADC_VALUE_MASK) * J36_ADC_FULL_SCALE_MV) >>
		   J36_ADC_VALUE_BITS) + J36_ADC_HW_OCV_TUNE_MV;

	if (mv < J36_HW_OCV_MIN_MV || mv > J36_HW_OCV_MAX_MV)
		return -1;
	return mv;
}

static void j36_hw_ocv_prime(struct j36_pmic *p)
{
	if (p->hw_ocv_done)
		return;
	p->hw_ocv_mv = j36_hw_ocv_read(p);
	p->hw_ocv_done = p->hw_ocv_mv > 0;

	/* Not decoration: when the published level looks wrong, the first question
	 * is which seed it came from, and this is the only place that can say. */
	if (p->hw_ocv_mv > 0)
		dev_info(p->dev,
			 "wakeup OCV latch %d mV (%d%%); seeding the gauge from the cell\n",
			 p->hw_ocv_mv,
			 j36_battery_percent_from_ocv(p->hw_ocv_mv));
	else
		dev_info_once(p->dev,
			 "wakeup OCV latch unreadable; will retry\n");
}

/* ══════════════════════════════════════════════════════════════════════════
 * READING DRVVBUS
 * ══════════════════════════════════════════════════════════════════════════ */

/*
 * True when this board is itself sourcing 5 V on the OTG port.
 *
 * mode == GPIO, direction == out, DOUT == 1 is exactly the state
 * j36_usb_phy_vbus(true) leaves the pad in, and reading it is cheaper and more
 * honest than asking the other driver: the pad IS the ground truth, a stale
 * answer is impossible, and neither module has to know the other exists.
 *
 * What the answer is FOR has changed twice, and it is worth being clear about it
 * here rather than only at the call sites.  It began as a veto over CHRDET, which
 * disarmed the charger and was removed for it.  It is now the thing that decides
 * HOW HARD TO DOUBT CHRDET: with the pad up this board is a candidate owner of the
 * pin, so the poll's measured-input bar rises to the pack and a charger has to
 * clear it.  It also still feeds usb/vbus_sourcing and the charging: line, and it
 * still disarms nothing unless chrin_shared is set.
 *
 * Any of the three not matching means the pad is not ours to interpret -- the LK
 * may have left it in a peripheral mode, a future board may not wire it at all --
 * and the safe reading of "I cannot tell" here is "not sourcing".
 */
static int j36_drvvbus_level(struct j36_pmic *p)
{
	unsigned int bank, bit, shift;
	u32 mode, dir, dout;

	if (!p->gpio || p->vbus_pin < 0)
		return -1;

	mode = readl(p->gpio + J36_GPIO_MODE +
		     (p->vbus_pin / J36_GPIO_PINS_PER_MODE_REG) *
		     J36_GPIO_BANK_STRIDE);
	shift = (p->vbus_pin % J36_GPIO_PINS_PER_MODE_REG) *
		J36_GPIO_MODE_FIELD_BITS;
	if (((mode >> shift) & J36_GPIO_MODE_MASK) != J36_GPIO_MODE_GPIO)
		return -1;

	bank = (p->vbus_pin / J36_GPIO_PINS_PER_BANK) * J36_GPIO_BANK_STRIDE;
	bit = p->vbus_pin % J36_GPIO_PINS_PER_BANK;

	dir = readl(p->gpio + J36_GPIO_DIR + bank);
	if (!(dir & BIT(bit)))
		return -1;

	dout = readl(p->gpio + J36_GPIO_DOUT + bank);
	return !!(dout & BIT(bit));
}

static bool j36_drvvbus_asserted(struct j36_pmic *p)
{
	return j36_drvvbus_level(p) > 0;
}

static void j36_gpio_select_gpio(struct j36_pmic *p, unsigned int pin)
{
	u32 mode = J36_GPIO_MODE +
		pin / J36_GPIO_PINS_PER_MODE_REG * J36_GPIO_BANK_STRIDE;
	u32 shift = pin % J36_GPIO_PINS_PER_MODE_REG * J36_GPIO_MODE_FIELD_BITS;

	writel(readl(p->gpio + mode) & ~(J36_GPIO_MODE_MASK << shift),
	       p->gpio + mode);
}

/* The MT6592 GPIO node has no gpiochip provider in this kernel. Use the
 * same active-low pads as LK, with atomic GPIO SET/CLR writes. */
static void j36_charge_led(struct j36_pmic *p, int color)
{
	unsigned int i;

	if (!p->charge_led_available || p->charge_led_color == color)
		return;
	for (i = 0; i < ARRAY_SIZE(p->charge_led_pads); ++i) {
		u32 pin = p->charge_led_pads[i];
		u32 bank = pin / J36_GPIO_PINS_PER_BANK * J36_GPIO_BANK_STRIDE;
		u32 bit = BIT(pin % J36_GPIO_PINS_PER_BANK);

		writel(bit, p->gpio + J36_GPIO_DOUT + bank + 4);
	}
	if (color >= 0 && color < ARRAY_SIZE(p->charge_led_pads)) {
		u32 pin = p->charge_led_pads[color];
		u32 bank = pin / J36_GPIO_PINS_PER_BANK * J36_GPIO_BANK_STRIDE;

		writel(BIT(pin % J36_GPIO_PINS_PER_BANK),
		       p->gpio + J36_GPIO_DOUT + bank + 8);
	}
	p->charge_led_color = color;
}

static void j36_charge_led_init(struct j36_pmic *p)
{
	unsigned int i;

	if (!p->gpio || of_property_read_u32_array(p->dev->of_node,
	    "j36,charge-led-pads", p->charge_led_pads, 3))
		return;
	for (i = 0; i < ARRAY_SIZE(p->charge_led_pads); ++i)
		if (p->charge_led_pads[i] > J36_GPIO_PIN_MAX)
			return;
	for (i = 0; i < ARRAY_SIZE(p->charge_led_pads); ++i) {
		u32 pin = p->charge_led_pads[i];
		u32 bank = pin / J36_GPIO_PINS_PER_BANK * J36_GPIO_BANK_STRIDE;
		u32 bit = BIT(pin % J36_GPIO_PINS_PER_BANK);

		/* Set inactive before selecting output, as in LK. */
		writel(bit, p->gpio + J36_GPIO_DOUT + bank + 4);
		writel(bit, p->gpio + 0x100 + bank + 8);
		writel(bit, p->gpio + J36_GPIO_DIR + bank + 4);
		j36_gpio_select_gpio(p, pin);
	}
	p->charge_led_available = true;
	p->charge_led_color = -2;
}

/* ══════════════════════════════════════════════════════════════════════════
 * BC1.2, THE CABLE CLASSIFIER
 * ══════════════════════════════════════════════════════════════════════════ */

/*
 * The mux bit, and the reason this driver knows about the PERI gate at all.  The
 * PHY window is behind PDN0, and an APB read of a gated MediaTek peripheral does
 * not fault -- it stalls the bus until the watchdog resets the board -- so the
 * gate is cleared before the first access and never after it.  The write is
 * idempotent and identical to the one j36_mt6592_usb_phy makes; whichever driver
 * gets there first, the second one changes nothing.
 */
static void j36_bc11_phy_mux(struct j36_pmic *p, bool on)
{
	u8 v;

	if (!p->usbphy || !p->pericfg)
		return;

	writel(J36_PERI_PDN0_ALL, p->pericfg + J36_PERI_PDN0_CLR);

	v = readb(p->usbphy + J36_PHY_R1A);
	if (on)
		v |= J36_PHY_R1A_GPIO_CTL;
	else
		v &= (u8)~J36_PHY_R1A_GPIO_CTL;
	writeb(v, p->usbphy + J36_PHY_R1A);
}

static void j36_bc11_bb_ctrl(struct j36_pmic *p, u32 v)
{
	if (j36_pmic_update(p, J36_CHR_CON18, J36_CHR_CON18_BB_CTRL,
			v ? J36_CHR_CON18_BB_CTRL : 0) < 0)
		p->bc11_io_error = true;
}

static void j36_bc11_rst(struct j36_pmic *p, u32 v)
{
	if (j36_pmic_update(p, J36_CHR_CON18, J36_CHR_CON18_RST,
			v ? J36_CHR_CON18_RST : 0) < 0)
		p->bc11_io_error = true;
}

static void j36_bc11_vsrc_en(struct j36_pmic *p, u32 v)
{
	if (j36_pmic_field(p, J36_CHR_CON18, J36_CHR_CON18_VSRC_EN_MASK,
		       J36_CHR_CON18_VSRC_EN_SHIFT, v) < 0)
		p->bc11_io_error = true;
}

static void j36_bc11_vref_vth(struct j36_pmic *p, u32 v)
{
	if (j36_pmic_field(p, J36_CHR_CON19, J36_CHR_CON19_VREF_VTH_MASK,
		       J36_CHR_CON19_VREF_VTH_SHIFT, v) < 0)
		p->bc11_io_error = true;
}

static void j36_bc11_cmp_en(struct j36_pmic *p, u32 v)
{
	if (j36_pmic_field(p, J36_CHR_CON19, J36_CHR_CON19_CMP_EN_MASK,
		       J36_CHR_CON19_CMP_EN_SHIFT, v) < 0)
		p->bc11_io_error = true;
}

static void j36_bc11_ipd_en(struct j36_pmic *p, u32 v)
{
	if (j36_pmic_field(p, J36_CHR_CON19, J36_CHR_CON19_IPD_EN_MASK,
		       J36_CHR_CON19_IPD_EN_SHIFT, v) < 0)
		p->bc11_io_error = true;
}

static void j36_bc11_ipu_en(struct j36_pmic *p, u32 v)
{
	if (j36_pmic_field(p, J36_CHR_CON19, J36_CHR_CON19_IPU_EN_MASK,
		       J36_CHR_CON19_IPU_EN_SHIFT, v) < 0)
		p->bc11_io_error = true;
}

static void j36_bc11_bias_en(struct j36_pmic *p, u32 v)
{
	if (j36_pmic_update(p, J36_CHR_CON19, J36_CHR_CON19_BIAS_EN,
			v ? J36_CHR_CON19_BIAS_EN : 0) < 0)
		p->bc11_io_error = true;
}

/* The comparator, read BEFORE the step's own teardown writes.  Reading it after
 * would read a comparator that had already been switched off, which is the bug
 * that the arm/retire split in the MVII state machine exists to prevent and that
 * the straight-line form here has to preserve by hand. */
static int j36_bc11_cmp_out(struct j36_pmic *p)
{
	u32 con18;
	int ret = j36_pmic_read(p, J36_CHR_CON18, &con18);

	if (p->bc11_io_error)
		return -EIO;

	if (ret)
		return ret < 0 ? ret : -EIO;
	return !!(con18 & J36_CHR_CON18_CMP_OUT);
}

static void j36_bc11_settle(struct j36_pmic *p, int type, int limit_ma,
			    const char *what)
{
	p->bc11_type = type;
	p->bc11_limit_ma = limit_ma;
	dev_info(p->dev, "BC1.2 says %s (%d mA input)\n", what, limit_ma);
}

/* Put the pins back whatever state the run was in.  Called on unplug, where the
 * classification is not merely stale but meaningless -- the next cable need not
 * be the same cable. */
static void j36_bc11_teardown(struct j36_pmic *p)
{
	j36_bc11_vsrc_en(p, 0);
	j36_bc11_vref_vth(p, 0);
	j36_bc11_cmp_en(p, 0);
	j36_bc11_ipu_en(p, 0);
	j36_bc11_ipd_en(p, 0);
	j36_bc11_bias_en(p, 0);
	j36_bc11_phy_mux(p, false);
}

static void j36_bc11_forget(struct j36_pmic *p)
{
	/* The synchronous classifier already released the data pins. Never
	 * touch the USB PHY here: MUSB may now own them. */
	p->bc11_done = false;
	p->bc11_type = POWER_SUPPLY_USB_TYPE_UNKNOWN;
	p->bc11_limit_ma = 0;
}

/*
 * The whole classification, inline, ~660 ms.
 *
 * MVII runs this as a state machine because it lives inside a frame pump; here it
 * is straight-line code on a workqueue, which makes it readable for the first
 * time.  Every drive write below is stock's, in stock's order and with stock's
 * values, INCLUDING the two quirks: step A1 leaves VREF_VTH at 2 rather than
 * clearing it, and step B1 drives IPD where the vendor's own comment says IPU.
 * Neither is corrected.  A charger classifier is a resistor-code guessing game
 * against real hardware in the wild, and "the vendor's sequence, exactly" is the
 * only version of it anyone has ever tested.
 *
 * The branch structure past DCD is the divergent, non-BC1.2 half: a charger that
 * answers the data-contact probe is speaking a proprietary D+/D- code, and A1/B1
 * and C1 are the Apple ladder.
 */
static void j36_bc11_run(struct j36_pmic *p)
{
	int avail;

	/* hw_bc11_init */
	p->bc11_io_error = false;
	j36_bc11_phy_mux(p, true);
	j36_bc11_bias_en(p, 1);
	j36_bc11_vsrc_en(p, 0);
	j36_bc11_vref_vth(p, 0);
	j36_bc11_cmp_en(p, 0);
	j36_bc11_ipu_en(p, 0);
	j36_bc11_ipd_en(p, 0);
	j36_bc11_rst(p, 1);
	j36_bc11_bb_ctrl(p, 1);
	msleep(J36_BC11_DWELL_INIT_MS);

	/* hw_bc11_DCD */
	j36_bc11_ipu_en(p, 2);
	j36_bc11_ipd_en(p, 1);
	j36_bc11_vref_vth(p, 1);
	j36_bc11_cmp_en(p, 2);
	msleep(J36_BC11_DWELL_DCD_MS);
	avail = j36_bc11_cmp_out(p);
	if (avail < 0)
		goto failed;
	j36_bc11_ipu_en(p, 0);
	j36_bc11_ipd_en(p, 0);
	j36_bc11_cmp_en(p, 0);
	j36_bc11_vref_vth(p, 0);

	if (avail) {
		/* hw_bc11_stepA1 */
		j36_bc11_ipu_en(p, 2);
		j36_bc11_vref_vth(p, 2);
		j36_bc11_cmp_en(p, 2);
		msleep(J36_BC11_DWELL_STEP_MS);
		avail = j36_bc11_cmp_out(p);
		if (avail < 0)
			goto failed;
		j36_bc11_ipu_en(p, 0);
		j36_bc11_cmp_en(p, 0);	/* VREF_VTH left at 2, as in stock */

		if (avail) {
			/* hw_bc11_stepB1 -- IPD where the comment says IPU */
			j36_bc11_ipd_en(p, 1);
			j36_bc11_vref_vth(p, 0);
			j36_bc11_cmp_en(p, 1);
			msleep(J36_BC11_DWELL_STEP_MS);
			avail = j36_bc11_cmp_out(p);
			if (avail < 0)
				goto failed;
			j36_bc11_ipu_en(p, 0);
			j36_bc11_cmp_en(p, 0);
			j36_bc11_vref_vth(p, 0);
			if (avail)
				j36_bc11_settle(p, POWER_SUPPLY_USB_TYPE_APPLE_BRICK_ID,
						J36_BC11_LIMIT_APPLE_2_1A_MA,
						"an Apple 2.1 A charger");
			else
				/*
				 * NONSTANDARD has no bucket of its own in
				 * power_supply's enum, and DCP is the closest
				 * honest one: it is a charger, not a host.  What
				 * actually differs is the limit, and that is
				 * carried in CURRENT_MAX, which is where anything
				 * making a decision should be looking anyway.
				 */
				j36_bc11_settle(p, POWER_SUPPLY_USB_TYPE_DCP,
						J36_BC11_LIMIT_NONSTD_MA,
						"a non-standard charger");
		} else {
			/* hw_bc11_stepC1 */
			j36_bc11_ipu_en(p, 1);
			j36_bc11_vref_vth(p, 2);
			j36_bc11_cmp_en(p, 1);
			msleep(J36_BC11_DWELL_STEP_MS);
			avail = j36_bc11_cmp_out(p);
			if (avail < 0)
				goto failed;
			j36_bc11_ipu_en(p, 0);
			j36_bc11_cmp_en(p, 0);
			j36_bc11_vref_vth(p, 0);
			j36_bc11_settle(p, POWER_SUPPLY_USB_TYPE_APPLE_BRICK_ID,
					avail ? J36_BC11_LIMIT_APPLE_1_0A_MA
					      : J36_BC11_LIMIT_APPLE_0_5A_MA,
					avail ? "an Apple 1.0 A charger"
					      : "an Apple 0.5 A charger");
		}
	} else {
		/* hw_bc11_stepA2 */
		j36_bc11_vsrc_en(p, 2);
		j36_bc11_ipd_en(p, 1);
		j36_bc11_vref_vth(p, 0);
		j36_bc11_cmp_en(p, 1);
		msleep(J36_BC11_DWELL_STEP_MS);
		avail = j36_bc11_cmp_out(p);
		if (avail < 0)
			goto failed;
		j36_bc11_vsrc_en(p, 0);
		j36_bc11_ipd_en(p, 0);
		j36_bc11_cmp_en(p, 0);

		if (!avail) {
			j36_bc11_settle(p, POWER_SUPPLY_USB_TYPE_SDP,
					J36_BC11_LIMIT_SDP_MA,
					"a standard USB host");
		} else {
			/* hw_bc11_stepB2 */
			j36_bc11_ipu_en(p, 2);
			j36_bc11_vref_vth(p, 1);
			j36_bc11_cmp_en(p, 1);
			msleep(J36_BC11_DWELL_STEP_MS);
			avail = j36_bc11_cmp_out(p);
			if (avail < 0)
				goto failed;
			j36_bc11_ipu_en(p, 0);
			j36_bc11_cmp_en(p, 0);
			j36_bc11_vref_vth(p, 0);
			if (avail)
				j36_bc11_settle(p, POWER_SUPPLY_USB_TYPE_DCP,
						J36_BC11_LIMIT_DCP_MA,
						"a dedicated charger");
			else
				j36_bc11_settle(p, POWER_SUPPLY_USB_TYPE_CDP,
						J36_BC11_LIMIT_CDP_MA,
						"a charging host");
		}
	}

	/* hw_bc11_done */
	j36_bc11_teardown(p);
	if (p->bc11_io_error) {
		j36_bc11_forget(p);
		dev_warn_ratelimited(p->dev, "BC1.2 register write failed; source rating unavailable\n");
		return;
	}
	p->bc11_done = true;
	return;

failed:
	j36_bc11_teardown(p);
	j36_bc11_forget(p);
	dev_warn_ratelimited(p->dev, "BC1.2 comparator unreadable; source rating unavailable\n");
}

/* ══════════════════════════════════════════════════════════════════════════
 * THE CHARGER
 * ══════════════════════════════════════════════════════════════════════════ */

/*
 * The watchdog, and the deal it represents.
 *
 * Armed if and only if charging, in the preloader, in LK and in the kernel, with
 * no exception -- and its expiry is what took VBAT down on a cell-less board,
 * because the preloader arms it and a port that does not know about it never
 * kicks it.  So it is armed here, from j36_charger_arm(), which runs on every
 * poll: the window is 4 s and the poll is 1 s.
 *
 * Two deliberate departures from stock, both about the expiry and not the timer.
 * INT_EN stays 0: this driver has no handler and nothing to do with the news, and
 * masked, an expiry is a charge that stops rather than an interrupt into nowhere.
 * And FLAG_WR is written 1 here and 0 in the disarm -- 1 clears the latched
 * expiry, 0 is part of shutting the timer down, and writing 0 to clear a latch
 * leaves the latch exactly where it was.
 *
 * Not routed through j36_pmic_update(): every write here is a kick whose value is
 * already in the register, so "already correct, skip it" would skip the point.
 */
static void j36_charger_watchdog_kick(struct j36_pmic *p)
{
	u32 con13, con15;

	if (!j36_pmic_read(p, J36_CHR_CON15, &con15)) {
		/* OUT set means the timer really had run out, which is the direct
		 * confirmation that this was what was holding the charger off
		 * rather than a plausible story about it. */
		if (con15 & J36_CHR_CON15_CHRWDT_OUT)
			dev_info_once(p->dev,
				      "CHRWDT had expired (CON15 OUT set); clearing the latch\n");
		j36_pmic_write(p, J36_CHR_CON15,
			       (con15 & ~(u32)J36_CHR_CON15_CHRWDT_INT_EN) |
			       J36_CHR_CON15_CHRWDT_FLAG_WR);
	}

	if (j36_pmic_read(p, J36_CHR_CON13, &con13))
		return;
	j36_pmic_write(p, J36_CHR_CON13,
		       (con13 & ~(u32)J36_CHR_CON13_CHRWDT_TD_MASK) |
		       J36_CHR_CON13_CHRWDT_TD_4S |
		       J36_CHR_CON13_CHRWDT_EN |
		       J36_CHR_CON13_CHRWDT_WR);

	/* Read back, rather than trusting that the write returned 0: pwrap
	 * acknowledges a transaction it delivered and cannot promise the charger
	 * block honoured it.  A watchdog that silently refused to arm is the
	 * no-charge bug again, and this is the only place it would be visible. */
	if (!j36_pmic_read(p, J36_CHR_CON13, &con13)) {
		if (con13 & J36_CHR_CON13_CHRWDT_EN)
			dev_info_once(p->dev,
				      "charger watchdog armed and kicked (CON13=%04x)\n",
				      con13);
		else
			dev_warn_once(p->dev,
				      "charger watchdog REFUSED TO ARM (CON13=%04x)\n",
				      con13);
	}
}

/* stock's charging_enable(FALSE), in its order: mask, stop, release the flag.
 * Called when the cable is out, i.e. when the kick above is no longer going to
 * happen -- an armed timer that nothing kicks is exactly the arrangement that
 * took a cell-less board's own rail down. */
static bool j36_charger_watchdog_disarm(struct j36_pmic *p)
{
	u32 reg;
	bool ok = true;

	if (j36_pmic_read(p, J36_CHR_CON15, &reg) ||
	    j36_pmic_write(p, J36_CHR_CON15,
			   reg & ~(u32)J36_CHR_CON15_CHRWDT_INT_EN))
		ok = false;
	if (j36_pmic_read(p, J36_CHR_CON13, &reg) ||
	    j36_pmic_write(p, J36_CHR_CON13,
			   reg & ~(u32)J36_CHR_CON13_CHRWDT_EN))
		ok = false;
	if (j36_pmic_read(p, J36_CHR_CON15, &reg) ||
	    j36_pmic_write(p, J36_CHR_CON15,
			   reg & ~(u32)J36_CHR_CON15_CHRWDT_FLAG_WR))
		ok = false;
	return ok;
}

/* The first CS_VTH step at or under what the port allows.  450 mA until BC1.2 has
 * said anything, which is the step stock LK uses and never changes. */
static u32 j36_cs_vth_code(int limit_ma)
{
	unsigned int i;

	if (limit_ma <= 0)
		return J36_CHR_CON4_CS_VTH_DEFAULT;
	if (limit_ma > J36_CS_VTH_CAP_MA)
		limit_ma = J36_CS_VTH_CAP_MA;

	for (i = 0; i < ARRAY_SIZE(j36_cs_vth_ma); ++i)
		if (j36_cs_vth_ma[i] <= limit_ma)
			return i;
	return J36_CHR_CON4_CS_VTH_DEFAULT;
}

/* VCHR feedback can reduce the current when the input sags, but cannot
 * establish a source's rating. Ramp only within the BC1.2 and board limits.
 * An unclassified DC/USB input retains the conservative default ceiling. */
static void j36_charge_input_step(struct j36_pmic *p, bool online,
                                  bool vchr_valid, int vchr_mv)
{
	u32 ceiling = j36_cs_vth_code(p->bc11_limit_ma);

	if (!online) {
		p->input_step_code = J36_CHR_CON4_CS_VTH_DEFAULT;
		p->input_good_polls = 0;
		return;
	}
	p->input_step_code = max(p->input_step_code, ceiling);
	if (!vchr_valid) {
		p->input_good_polls = 0;
		return;
	}
	if (vchr_mv < 4600) {
		p->input_good_polls = 0;
		if (p->input_step_code + 1 < ARRAY_SIZE(j36_cs_vth_ma))
			++p->input_step_code;
	} else if (vchr_mv >= 4800 && p->input_step_code > ceiling) {
		if (++p->input_good_polls >= 5) {
			--p->input_step_code;
			p->input_good_polls = 0;
		}
	} else {
		p->input_good_polls = 0;
	}
}

/* The CV setpoint as the register currently holds it, in microvolts, for
 * CONSTANT_CHARGE_VOLTAGE.  -1 when it cannot be read. */
static int j36_charger_cv_uv(struct j36_pmic *p)
{
	u32 con3;

	if (j36_pmic_read(p, J36_CHR_CON3, &con3))
		return -1;
	return j36_cv_mv[con3 & J36_CHR_CON3_CV_MASK] * 1000;
}

/*
 * ── THE OPERATOR CV HOLD ──
 *
 * Writing constant_charge_voltage by hand is how you find out what this pack
 * does at a setpoint, and the re-arm above would otherwise stamp 4200 mV back
 * over it inside a second -- the operator would watch their value evaporate and
 * conclude the write did not take.  So an accepted write buys a few seconds
 * during which the periodic arm leaves CHR_CON3 alone: long enough to read a
 * current back, short enough that a forgotten override cannot leave the board on
 * a wrong setpoint indefinitely.
 *
 * Thirty seconds rather than MVII's three, and the difference is the operator.
 * There the caller is a console command in a loop; here it is a person at a
 * shell running cat, and three seconds is not enough time to type the second
 * command.
 */
#define J36_CV_HOLD_LINGER_MS		30000

static bool j36_cv_operator_holds(struct j36_pmic *p, ktime_t now)
{
	if (!p->cv_hold)
		return false;
	/* Clock backwards: assume held.  Erring towards leaving the operator's
	 * value alone costs one stale setpoint; erring the other way overwrites
	 * a register somebody is in the middle of measuring. */
	if (ktime_before(now, p->cv_hold))
		return true;
	return ktime_ms_delta(now, p->cv_hold) < J36_CV_HOLD_LINGER_MS;
}

/*
 * The code for a requested setpoint: the LOWEST table entry that still reaches
 * it.  The table is not sorted -- 4162 mV sits at code 13 between 4425 and 4175,
 * and three values appear twice -- so this is a scan and not a search, and the
 * tie is broken towards the lower code because that is the one stock uses.
 *
 * Returns < 0 when nothing in the table reaches the request.
 */
static int j36_cv_code_for_uv(int uv)
{
	int mv = uv / 1000;
	int best = -1;
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(j36_cv_mv); ++i) {
		if (j36_cv_mv[i] < mv)
			continue;
		if (best < 0 || j36_cv_mv[i] < j36_cv_mv[best])
			best = i;
	}
	return best;
}

/*
 * Take an operator's setpoint.
 *
 * The one refusal is the one that has killed a board: LOWERING the CV below the
 * node.  The charger's output IS the system rail here -- no power-path FET --
 * and a CV loop told to regulate to a voltage the node has already passed does
 * not coast, it collapses the rail, in under a millisecond and with no cell
 * fitted to hold it up.  MVII takes any code the console offers because there
 * the operator is holding the board in their hand with a bench supply on it; a
 * sysfs file is reachable from a script, and this one refuses instead.
 *
 * Everything else is allowed, including values above 4200: raising is the safe
 * direction, and VBAT_OV at 4300 mV is still armed underneath whatever is
 * written here.
 */
static int j36_charger_cv_set(struct j36_pmic *p, int uv)
{
	int code = j36_cv_code_for_uv(uv);
	unsigned long flags;
	int node_uv, readback;

	/* The worker rewrites p->pub wholesale once a second and this path runs
	 * from a userspace write, so the one field the refusal turns on is taken
	 * under the lock rather than read out from under a store. */
	spin_lock_irqsave(&p->lock, flags);
	node_uv = p->pub.voltage_uv;
	spin_unlock_irqrestore(&p->lock, flags);

	if (!charge)
		return -EPERM;
	if (code < 0)
		return -ERANGE;
	if (node_uv > 0 && j36_cv_mv[code] * 1000 < node_uv) {
		dev_warn(p->dev,
			 "refusing CV %d uV: the node is at %d uV and this charger cannot sink\n",
			 uv, node_uv);
		return -ERANGE;
	}

	/* < 0 is the failure; 1 "changed" and 0 "already correct" are both fine,
	 * and the second is the common one when an operator re-writes the value
	 * they just set to refresh the hold. */
	if (j36_pmic_field(p, J36_CHR_CON3, J36_CHR_CON3_CV_MASK, 0, code) < 0)
		return -EIO;

	/* Refreshed on every accepted write, including one that changed nothing:
	 * the operator asked for this value, so keep the re-arm out of it either
	 * way. */
	p->cv_hold = ktime_get();

	readback = j36_charger_cv_uv(p);
	if (readback < 0)
		return -EIO;
	if (readback != j36_cv_mv[code] * 1000) {
		dev_warn(p->dev, "CV write did not take (asked %d uV, reads %d uV)\n",
			 j36_cv_mv[code] * 1000, readback);
		return -EIO;
	}

	dev_info(p->dev, "CV set to %d mV by hand; the re-arm will leave it alone for %d s\n",
		 j36_cv_mv[code], J36_CV_HOLD_LINGER_MS / 1000);
	return 0;
}

/*
 * Stock charging_hw_init() on a supply transition, then service the charger.
 *
 * The order is load-bearing at three points and the rest is stock's:
 *
 *   - USBDL is left FIRST, ahead of every other charger write, because until it
 *     lands none of them reach the block. The running-power handoff owns it.
 *   - the CV target is written BEFORE CS_EN/CSDAC_EN/CHR_EN, so the loop comes up
 *     against the right setpoint rather than being corrected after the fact.
 *   - the watchdog is kicked immediately before the enable, where all three stock
 *     paths put it, because on this PMIC the charger gates on it.
 *
 * Program the stock voltage-table field before enabling input overvoltage
 * protection. Use the 6 V entry for this 5 V input board.
 */
static void j36_charger_arm(struct j36_pmic *p, bool online)
{
	u32 con0, con4, code;

	if (!charge)
		return;

	/* Do not reconfigure the charger or reset USBDL on battery power.
	 * Only stop a previously active charger at the supply transition. */
	if (!online) {
		if (!p->charger_state_known) {
			u32 watchdog, cv;

			/* A battery-only cold boot normally inherits an idle charger.
			 * Confirm that state without rewriting the preloader's registers.
			 * If the bus is unavailable, retry on the next poll. */
			if (j36_pmic_read(p, J36_CHR_CON0, &con0) ||
			    j36_pmic_read(p, J36_CHR_CON13, &watchdog) ||
			    j36_pmic_read(p, J36_CHR_CON23, &cv))
				return;
			if (!(con0 & (J36_CHR_CON0_CSDAC_EN | J36_CHR_CON0_CHR_EN)) &&
			    !(watchdog & J36_CHR_CON13_CHRWDT_EN) &&
			    !(cv & J36_CHR_CON23_HWCV_EN)) {
				p->charger_state_known = true;
				p->charger_active = false;
			}
		}
		if (!p->charger_state_known || p->charger_active) {
			/* Stock boot.img charging_enable(FALSE) at c05147b4:
			 * watchdog interrupt, watchdog enable, watchdog flag,
			 * CSDAC enable, charger enable, hardware CV enable.
			 * Keep the battery supply and USBDL untouched. */
			bool watchdog_off = j36_charger_watchdog_disarm(p);
			int csdac_off = j36_pmic_update(p, J36_CHR_CON0,
				J36_CHR_CON0_CSDAC_EN, 0);
			int charger_off = j36_pmic_update(p, J36_CHR_CON0,
				J36_CHR_CON0_CHR_EN, 0);
			int cv_off = j36_pmic_update(p, J36_CHR_CON23,
				J36_CHR_CON23_HWCV_EN, 0);

			p->charger_state_known = watchdog_off && csdac_off >= 0 &&
				charger_off >= 0 && cv_off >= 0;
			if (p->charger_state_known) {
				p->charger_active = false;
				dev_info(p->dev, "charger idle; battery supply remains under PMIC control\n");
			}
		}
		p->charge_step_ma = -1;
		return;
	}

	p->charger_state_known = false;
	if (!p->charger_active) {
		j36_pmic_update(p, J36_CHR_CON23, J36_CHR_CON23_VCDT_MODE, 0);
		j36_pmic_update(p, J36_CHR_CON6, J36_CHR_CON6_VBAT_OV_VTH_MASK,
				J36_CHR_CON6_VBAT_OV_EN |
				J36_CHR_CON6_VBAT_OV_VTH_4300MV);
		j36_pmic_update(p, J36_CHR_CON7, J36_CHR_CON7_BATON_HT_EN,
				J36_CHR_CON7_BATON_EN);
		j36_pmic_update(p, J36_CHR_CON23, 0, J36_CHR_CON23_ULC_DET_EN);
		j36_pmic_update(p, J36_CHR_CON22, J36_CHR_CON22_LOW_ICH_DB_MASK,
				J36_CHR_CON22_LOW_ICH_DB_DEFAULT);
		if (j36_pmic_update(p, J36_CHR_CON1, J36_CHR_CON1_VCDT_HV_VTH_MASK,
				    J36_CHR_CON1_VCDT_HV_VTH_6000MV) < 0)
			return;
		if (j36_pmic_update(p, J36_CHR_CON0, 0, J36_CHR_CON0_VCDT_HV_EN) < 0)
			return;
	}

	/*
	 * The charge current, from what BC1.2 said the port can give.
	 *
	 * READ THE FIELD BACK; DO NOT INFER IT FROM THE WRITE.  j36_pmic_update
	 * returns 1 for "a write happened" and 0 for "already correct", and on a
	 * function that runs once a second the second arm is by far the common
	 * one -- the field is right after the first pass.  Publishing off the ==1
	 * arm therefore latches nothing on any boot where CHR_CON4 already held
	 * this code, and the reported step stays unknown until an unplug moves
	 * the field out from under it and makes the replug's arm a real write.
	 * MVII shipped exactly that bug, and it presented as "the mA reading only
	 * appears after you unplug and plug back in".
	 *
	 * What is published is what the charger is SET TO rather than what we
	 * meant to set it to, which is also the right answer if anything else
	 * ever moves the field.
	 */
	code = max(j36_cs_vth_code(p->bc11_limit_ma), p->input_step_code);
	j36_pmic_update(p, J36_CHR_CON4, J36_CHR_CON4_CS_VTH_MASK, code);
	if (j36_pmic_read(p, J36_CHR_CON4, &con4) == 0) {
		int step = j36_cs_vth_ma[con4 & J36_CHR_CON4_CS_VTH_MASK];

		/* Keyed on the step rather than on the requested code, so a write
		 * that silently did not take says so by printing the step the
		 * charger is really on.  A failed read leaves the last value
		 * alone rather than printing a zero beside a stale one. */
		if (p->charge_step_ma != step) {
			p->charge_step_ma = step;
			dev_info(p->dev,
				 "charge current %d mA (CS_VTH=%u, port allows %d mA)\n",
				 step, con4 & J36_CHR_CON4_CS_VTH_MASK,
				 p->bc11_limit_ma > 0 ? p->bc11_limit_ma : 0);
		}
	}

	/*
	 * ══ THE CV TARGET, WHICH NOTHING HAD EVER WRITTEN ══
	 *
	 * CHR_CON3[4:0] powers on at 29, and code 29 is 4162 mV.  The node sits at
	 * 4183.  The setpoint was twenty-one millivolts BELOW the cell, and a CV
	 * loop asked to regulate to a voltage the pack has already passed sources
	 * nothing, because a charger cannot sink.  Every other register armed here
	 * was armed correctly and then handed a target the pack had already
	 * cleared.
	 *
	 * Raising is the safe direction and lowering is not: a CV sweep downwards
	 * killed a cell-less board in under a millisecond, because the charger's
	 * output is the system rail.
	 */
	if (!j36_cv_operator_holds(p, ktime_get()) &&
	    j36_pmic_update(p, J36_CHR_CON3, J36_CHR_CON3_CV_MASK,
			    J36_CHR_CON3_CV_4200MV) == 1) {
		/* Read back.  A silently ignored write would look exactly like
		 * this bug still being present, which is how it survived as long
		 * as it did. */
		int uv = j36_charger_cv_uv(p);

		if (uv == 4200 * 1000)
			dev_info(p->dev, "CV target set to 4200 mV, read back ok\n");
		else
			dev_warn(p->dev, "CV target write did not take (read back %d uV)\n",
				 uv);
	}

	/* The CSDAC ramp: one step up, two down, four-unit delay, unit step.
	 * Stock's values, and the reason the arm sequence does not slam the node. */
	j36_pmic_update(p, J36_CHR_CON20, J36_CHR_CON20_CSDAC_RAMP_MASK,
			J36_CHR_CON20_CSDAC_STP_INC_1 |
			J36_CHR_CON20_CSDAC_STP_DEC_2);
	j36_pmic_update(p, J36_CHR_CON21, J36_CHR_CON21_CSDAC_RAMP_MASK,
			J36_CHR_CON21_CSDAC_DLY_4 | J36_CHR_CON21_CSDAC_STP_1);
	j36_pmic_update(p, J36_CHR_CON2, 0,
			J36_CHR_CON2_VBAT_CV_EN | J36_CHR_CON2_CS_EN);
	j36_pmic_update(p, J36_CHR_CON23, 0,
			J36_CHR_CON23_CSDAC_MODE | J36_CHR_CON23_HWCV_EN);

	j36_charger_watchdog_kick(p);

	/* Stock charging_enable: CSDAC, PCHR_FLAG_EN, then CHR_EN. */
	j36_pmic_update(p, J36_CHR_CON0, 0, J36_CHR_CON0_VCDT_HV_EN |
			J36_CHR_CON0_CSDAC_EN);
	j36_pmic_update(p, J36_CHR_CON10, 0, J36_CHR_CON10_PCHR_FLAG_EN);
	j36_pmic_update(p, J36_CHR_CON0, 0, J36_CHR_CON0_CHR_EN);

	if (!j36_pmic_read(p, J36_CHR_CON0, &con0)) {
		p->charger_active = !!(con0 & J36_CHR_CON0_CHR_EN);
		p->charger_state_known = true;
		dev_dbg(p->dev, "armed, CHR_CON0=%04x\n", con0);
	}
}

/* ══════════════════════════════════════════════════════════════════════════
 * THE GAUGE
 * ══════════════════════════════════════════════════════════════════════════ */

/*
 * The termination ladder.  Full is a sequence, not a threshold: six consecutive
 * samples that say the pack has stopped taking charge -- either within 150 mA of
 * zero, or with the coulomb integrator saturated -- and only after the node has
 * been seen at or above the top-off voltage at least once in this charge run.
 *
 * Once full, ONE thing clears it, and it is a fact about the cell: the pack
 * relaxing under the recharge voltage for the same six samples.  Not the cable
 * coming out, and emphatically not `online' going false, which on this board is
 * a comparator on a pin the board itself drives.
 */
static void j36_ladder_advance(struct j36_pmic *p, bool online, int bat_mv,
			       int ma, bool ma_valid)
{
	bool saturated;

	/*
	 * ── AN UNPLUG ENDS THE CHARGE RUN.  IT DOES NOT EMPTY THE PACK ──
	 *
	 * AND THIS IS THE "0% AFTER A FULL CHARGE" REPORT.  This branch used to
	 * clear charge_full as well, on the reading that "nothing about full is
	 * meaningful once the cable is out".  That reading is wrong twice over.
	 *
	 * It is wrong on its own terms: full is a statement about the PACK, and a
	 * pack that was full one second ago is still full the next.  What un-fulls
	 * it is the cell relaxing under the recharge line, which the block below
	 * already tests, six samples deep, and which is just as true unplugged.
	 *
	 * And it is wrong about `online' ON THIS BOARD IN PARTICULAR.  The file's
	 * header comment says it: the veto "moves the report, the plug edge, the
	 * gauge and the ladder unconditionally", because CHRIN sits on the OTG
	 * port's own 5 V net and a comparator on a pin this board drives cannot be
	 * taken at face value.  So `online' goes false here for reasons that have
	 * nothing whatever to do with the cell -- one lost VCHR conversion, one
	 * charger sagging under load past the bar, the pad coming up.  Every one of
	 * those used to throw the full latch away.
	 *
	 * Losing it is not cosmetic, because charge_full is what PINS the level in
	 * j36_gauge_percent().  The moment it goes, a full pack is handed to the
	 * two paths that can only walk downward -- the empty ramp at one percent
	 * per second and the slew at one per thirty -- with a target computed from
	 * a system node that this board's own OTG port is loading.  A hundred
	 * seconds down one, fifty minutes down the other: "a few minutes/hours of
	 * charge", and then 0%.
	 *
	 * What an unplug DOES end is the run.  full_count and topoff_seen are the
	 * run's state, so the next cable in has to earn top-off and its six samples
	 * from scratch; that part was right and is kept.
	 */
	if (!online) {
		p->full_count = 0;
		p->topoff_seen = false;
	} else if (bat_mv >= J36_V_CC2TOPOFF_MV) {
		p->topoff_seen = true;
	}

	if (p->charge_full) {
		/*
		 * ── LEAVING FULL IS ALSO A SEQUENCE ──
		 *
		 * AND THIS IS THE 99-100-99 FLICKER.  Earning full takes six samples
		 * in a row; losing it took ONE, and the one it took was a comparison
		 * against 4110 mV of a node that sits only a little above that at the
		 * charger's setpoint.  A single ADC sample dipping a few counts under
		 * the line therefore threw the latch away, the level fell back to the
		 * 99% cap, the ladder spent another six seconds re-earning it, and the
		 * display walked 99 - 100 - 99 forever.
		 *
		 * A real recharge is not a sample, it is a condition: the pack has
		 * genuinely relaxed away from the setpoint and stayed there.  Requiring
		 * the same six in a row costs six seconds of latency on a transition
		 * that only matters over hours, and it makes the latch mean what its
		 * name says.
		 */
		if (bat_mv > 0 && bat_mv < J36_RECHARGING_MV) {
			if (++p->recharge_count >= J36_FULL_CHECK_TIMES) {
				p->charge_full = false;
				p->full_count = 0;
				p->recharge_count = 0;
				dev_info(p->dev, "battery no longer full (%d mV, under the %d mV recharge line)\n",
					 bat_mv, J36_RECHARGING_MV);
			}
		} else {
			p->recharge_count = 0;
		}
		return;
	}
	p->recharge_count = 0;

	/* Earning full needs a charger.  Losing it, above, does not. */
	if (!online || !p->topoff_seen)
		return;

	/*
	 * ── THE OTHER WAY TO BE FULL: THE INTEGRATOR HAS SATURATED ──
	 *
	 * MVII's ladder has this rung and this one did not, and on this board it is
	 * the rung that matters, because the shunt this driver reads carries the
	 * NET current -- charger in, minus everything the system is taking out of
	 * VBAT, including the 5 V the OTG port sources for the whole uptime.  A
	 * charger still sourcing several hundred milliamps into a pack that is
	 * taking none of it therefore never shows up here as a small current, and
	 * the six-in-a-row below never completes.  That leaves the level held at
	 * the 99% cap in j36_gauge_percent() with no way out of it, which is what
	 * stock spends MAX_CV_CHARGING_TIME waiting for and what this ladder was
	 * meant to replace.
	 *
	 * Having delivered a whole pack's worth of coulombs with the node at or
	 * past top-off IS the full condition; there is no more capacity to give and
	 * nothing above 100% to show.  A live run that started depleted and has
	 * reached soc_dep == 0 is exactly that statement, and the saturation in the
	 * charging branch of j36_gauge_percent() is what makes it stick rather than
	 * drift on past.
	 *
	 * Either way it is still SIX CONSECUTIVE samples, so neither one noisy
	 * saturated reading nor a brief current dip latches full on its own.
	 *
	 * `> 0' AND NOT MVII'S `>= 0', DELIBERATELY.  A run that began at 100% has
	 * delivered nothing, so its soc_dep == 0 is where it started and not where
	 * the coulombs put it -- and this driver can start there without evidence.
	 * Boot with a cable in and an unreadable OCV latch and the seed is taken
	 * off the rail, which with no power-path FET is the charger's setpoint
	 * whatever the pack holds; top-off is then "seen" off that same rail.  MVII
	 * parks for a few seconds and never meets that case.  This runs for days.
	 */
	saturated = p->soc_car_base > 0 && p->soc_dep == 0;

	/* An unknown current is not a small current. */
	if (!saturated && !ma_valid) {
		p->full_count = 0;
		return;
	}

	/*
	 * ── A BAND AROUND ZERO, NOT A ONE-SIDED THRESHOLD ──
	 *
	 * AND THIS IS WHY THE LEVEL SAT AT 99 AND NEVER MOVED.  At termination the
	 * charger holds the node at its CV setpoint and the pack takes nothing, so
	 * what this driver measures is a couple of millivolts across a 68 mOhm
	 * shunt -- a handful of ADC counts, which is noise, and noise has a sign.
	 * Rejecting `ma < 0' therefore threw away the negative half of a reading
	 * centred on zero: the six-in-a-row count was cleared every second or two,
	 * charge_full could never be earned, and the 99% cap in the gauge -- which
	 * is only meant to hold until the ladder says otherwise -- had no way out.
	 *
	 * What disqualifies a full pack is CURRENT, in either direction.  In means
	 * it is still filling; more than a trickle out means the charger cannot
	 * carry the system and the pack is being drained.  Both are the same
	 * question about magnitude, so one threshold answers both ends of it.
	 */
	if (!saturated &&
	    (ma > J36_CHARGING_FULL_CURRENT_MA ||
	     ma < -J36_CHARGING_FULL_CURRENT_MA)) {
		p->full_count = 0;
		return;
	}
	if (++p->full_count >= J36_FULL_CHECK_TIMES) {
		p->full_count = 0;
		p->charge_full = true;
		if (saturated)
			dev_info(p->dev,
				 "battery full (six samples past top-off with a whole pack's worth of charge delivered)\n");
		else
			dev_info(p->dev,
				 "battery full (six samples within %d mA of zero past top-off)\n",
				 J36_CHARGING_FULL_CURRENT_MA);
	}
}

/*
 * MT6323 stock uses the retained RTC SOC, wakeup OCV and BATSNS to
 * initialize its software gauge. CHRIN voltage and the negotiated input
 * limit are charger telemetry; neither is a battery measurement.
 *
 * Keep the established SOC across input transitions. The stock hardware
 * current/coulomb callbacks are stubs, so the ISENSE/BATSNS difference is
 * only an estimate of charge current, not a hardware coulomb counter.
 */
static int j36_gauge_percent(struct j36_pmic *p, int online, int bat_mv,
			     int ma, bool ma_valid, bool fresh, int *out_ocv_mv)
{
	const ktime_t now = ktime_get();
	int ocv, pct, target_dep;
	bool charging = online == 1 && ma_valid && ma > 0;

	*out_ocv_mv = -1;
	if (p->soc_dep < 0 && p->rtc_soc_loaded && p->rtc_soc > 0) {
		p->soc_dep = 100 - p->rtc_soc;
		p->soc_slew = now;
		dev_info(p->dev, "restored RTC fuel gauge %d%%\n", p->rtc_soc);
	}

	/* Wait for a fresh, settled battery sample after any input edge.
	 * Do not integrate over missing samples or a suspended worker. */
	if (!fresh || bat_mv <= 0 || p->batsns.n < J36_ADC_MEDIAN) {
		p->soc_car_time = 0;
		return p->soc_dep >= 0 ? 100 - p->soc_dep : -1;
	}

	ocv = j36_battery_ocv_mv(bat_mv, charging ? ma : 0);
	*out_ocv_mv = ocv;
	pct = j36_battery_percent_from_ocv(ocv);
	if (pct < 0)
		return p->soc_dep >= 0 ? 100 - p->soc_dep : -1;
	target_dep = 100 - clamp(pct, 0, 100);

	if (p->soc_dep < 0) {
		int wake_pct = p->hw_ocv_mv > 0 ?
			j36_battery_percent_from_ocv(p->hw_ocv_mv) : -1;

		/* With no saved SOC, prefer the wake latch on charge. On
		 * battery power the settled live BATSNS can correct a stale
		 * latch. A zero RTC spare is also the stock erased value. */
		if (wake_pct >= 0 && (online != 0 ||
		    abs(p->hw_ocv_mv - ocv) <= 120)) {
			/* A depleted wake latch can be stale. Stock also
			 * compares it to five live battery-sense samples. */
			if (wake_pct > 0 || pct < 10 || !charging)
				target_dep = 100 - clamp(wake_pct, 0, 100);
		} else if (online != 0 && !charging) {
			return -1;
		}
		/* Report a provisional measurement while RTC access is
		 * failing. Keep the seed open for a later successful read. */
		if (!p->rtc_soc_loaded)
			return 100 - target_dep;
		p->soc_dep = target_dep;
		p->soc_slew = now;
		dev_info(p->dev, "gauge seed %d%%: VBAT=%d OCV=%d wake=%d mV\n",
			 100 - p->soc_dep, bat_mv, ocv, p->hw_ocv_mv);
	} else if (charging) {
		s64 elapsed = p->soc_car_time ?
			ktime_us_delta(now, p->soc_car_time) : 0;

		if (p->soc_car_base < 0) {
			p->soc_car_base = p->soc_dep;
			p->soc_car = 0;
		} else if (elapsed > 0 && elapsed <= (s64)p->poll_ms * 2000) {
			p->soc_car += (s64)ma * elapsed;
			p->soc_dep = max(0, p->soc_car_base -
				(int)div64_s64(p->soc_car, J36_SOC_CAR_PER_PCT));
			if (!p->soc_dep)
				p->soc_car = (s64)p->soc_car_base *
					J36_SOC_CAR_PER_PCT;
		}
		p->soc_car_time = now;
		p->soc_charge_time = now;
		p->soc_slew = now;
	} else {
		p->soc_car_time = 0;
		if (online != 1 || !p->soc_charge_time ||
		    ktime_us_delta(now, p->soc_charge_time) >= J36_SOC_CAR_GRACE_US) {
			p->soc_car_base = -1;
			p->soc_car = 0;
		}

		/* Only battery-powered, settled samples can correct the
		 * absolute estimate. A sagging input must not drain SOC. */
		if (online == 0 &&
		    ktime_us_delta(now, p->soc_slew) >= J36_SOC_SLEW_INTERVAL_US) {
			if (p->soc_dep < target_dep)
				++p->soc_dep;
			else if (p->soc_dep > target_dep)
				--p->soc_dep;
			p->soc_slew = now;
		}
	}

	if (p->charge_full) {
		p->soc_dep = 0;
		p->soc_car_base = -1;
		p->soc_car = 0;
	}
	return 100 - clamp(p->soc_dep, 0, 100);
}

static int j36_gauge_status(struct j36_pmic *p, bool online, int ma, bool ma_valid)
{
	if (!online)
		return POWER_SUPPLY_STATUS_DISCHARGING;
	if (p->charge_full)
		return POWER_SUPPLY_STATUS_FULL;
	/* A cable with an unmeasurable current is not NOT_CHARGING -- it is
	 * unknown, and saying NOT_CHARGING would be an assertion about the charger
	 * drawn from the state of this driver's ring buffers. */
	if (!ma_valid)
		return POWER_SUPPLY_STATUS_UNKNOWN;
	return ma > 0 ? POWER_SUPPLY_STATUS_CHARGING
		      : POWER_SUPPLY_STATUS_NOT_CHARGING;
}

/* ══════════════════════════════════════════════════════════════════════════
 * THE POLL
 * ══════════════════════════════════════════════════════════════════════════ */

/*
 * CHRDET is a live comparator on the CHRIN pin: no arming, no settling, one pwrap
 * read.  What it is NOT is proof of a charger, because a comparator reports a
 * supply and does not care whose -- and this board's own 5 V is on that pin.  So
 * this function answers the narrow question, "is the pin above the detect
 * threshold", and the poll decides what that is worth against a measurement of the
 * same pin.  See the second half of the block comment at the top of this file.
 *
 * The answer matters twice over, and the second time is the one that bit: the poll
 * feeds it straight into j36_charger_arm(), so a zero here is not a display
 * decision.  It disarms the charger.  Everything this function returns 0 for is a
 * board that does not charge -- which is exactly why the poll's veto is applied to
 * a copy and never to the value that reaches the arm.
 *
 * DRVVBUS is read here too, but only for the chrin_shared interlock and the line
 * below it; the doubt it now casts on CHRDET is cast in the poll, where there is a
 * measurement to cast it with.
 *
 * `flags' takes CHR_CON0 as it was read, for the caller that wants the other
 * three comparators in the same word to say something about a CHRDET it does not
 * believe.  NULL is fine; the DRVVBUS interlock returns before there is one.
 */
static int j36_charger_online(struct j36_pmic *p, u32 *flags)
{
	bool sourcing = j36_drvvbus_asserted(p);
	u32 con0;
	int online;

	if (flags)
		*flags = 0;

	if (chrin_shared && sourcing) {
		if (!p->vbus_warned) {
			p->vbus_warned = true;
			/*
			 * j36_mt6592_usb_phy drops this pad and re-measures the
			 * port whenever what is on it has not become a USB device,
			 * so on a one-connector board a charger that arrived while
			 * the port was hosting is found within about ten seconds
			 * and this line is followed by the pad going low.  See
			 * attach_grace_polls in that driver.
			 */
			dev_info(p->dev,
				 "chrin_shared is set and DRVVBUS is asserted: CHRDET is being read as this board's own boost -- charger held off until the port stands down\n");
		}
		return 0;
	}

	if (j36_pmic_read(p, J36_CHR_CON0, &con0))
		return -1;
	online = (con0 & J36_CHR_CON0_CHRDET) ? 1 : 0;
	if (flags)
		*flags = con0;

	/*
	 * Said once, and only because the old behaviour was to refuse here: a
	 * reader who knows this driver's history should be able to see in the log
	 * that the two-at-once case happened and was charged through.  The flag is
	 * the same one the branch above uses -- chrin_shared decides which of the
	 * two lines it can ever carry, so they never contend for it.
	 *
	 * It says "and" rather than "so": the pad being up and the pin being above
	 * threshold at the same time is the ordinary state of this board and is not
	 * by itself a charger, which is what the poll's bar is for.  The charger is
	 * armed either way, which is the part worth recording here.
	 */
	if (!sourcing || !online) {
		p->vbus_warned = false;
	} else if (!p->vbus_warned) {
		p->vbus_warned = true;
		dev_info(p->dev,
			 "the OTG port is sourcing 5 V and the CHRIN pin is above the detect threshold at the same time: ordinary on this board, the charger is armed, and whether it is a charger or our own 5 V is decided against the measured input\n");
	}

	return online;
}

/*
 * Called from the fixed-peripheral MUSB worker with the controller awake.
 * The caller owns the data lines and permits probing only before SOFTCONN.
 * CHRDET alone cannot distinguish the separate DC inlet from an OTG cable.
 */
int j36_pmic_usb_source(int vbus, bool probe, bool data_session)
{
	struct j36_pmic *p;
	bool source_off;
	int raw, ret = 0;

	if (!dc_only && (probe || vbus < 0))
		mutex_lock(&j36_source_lock);
	else if (!mutex_trylock(&j36_source_lock))
		return -EAGAIN;
	p = READ_ONCE(j36_pmic_singleton);
	if (!p || (!bc11 && !dc_only)) {
		ret = -ENODEV;
		goto out;
	}
	source_off = j36_drvvbus_level(p) == 0;
	p->otg_vbus_known = vbus >= 0 && source_off;
	p->otg_vbus_sample = jiffies;
	if (dc_only) {
		/* Data-session state is independent of the charger. An unknown
		 * sample must not retain a previous positive VBUS observation. */
		p->otg_source = p->otg_vbus_known && vbus > 0;
		p->otg_data = data_session && source_off;
		goto out;
	}
	if (!p->otg_vbus_known || vbus == 0) {
		p->otg_data = false;
		if (p->otg_source) {
			j36_bc11_forget(p);
			p->otg_source = false;
			p->input_step_code = max_t(u32, p->input_step_code,
						  J36_CHR_CON4_CS_VTH_DEFAULT);
			p->input_good_polls = 0;
			if (charge)
				j36_pmic_update(p, J36_CHR_CON4,
						J36_CHR_CON4_CS_VTH_MASK,
						p->input_step_code);
		}
		goto out;
	}

	if (!p->otg_source) {
		j36_bc11_forget(p);
		p->otg_source = true;
	}
	/* A real USB data session is evidence for an SDP or CDP. Keep a
	 * verified CDP, otherwise use the conservative SDP ceiling. */
	if (data_session) {
		p->otg_data = true;
		if (p->bc11_type != POWER_SUPPLY_USB_TYPE_CDP &&
		    p->bc11_type != POWER_SUPPLY_USB_TYPE_SDP) {
			j36_bc11_settle(p, POWER_SUPPLY_USB_TYPE_SDP,
					J36_BC11_LIMIT_SDP_MA,
					"a USB data host");
			p->bc11_done = true;
			p->input_step_code = max_t(u32, p->input_step_code,
						  J36_CHR_CON4_CS_VTH_DEFAULT);
			p->input_good_polls = 0;
		}
		goto out;
	}
	if (p->bc11_done || !probe)
		goto out;
	if (!p->usbphy || !p->pericfg || !j36_pwrap_up(p) ||
	    j36_charger_online(p, NULL) != 1 ||
	    j36_adc_convert(p, J36_ADC_VCHR_CHANNEL, J36_ADC_VCHR_DATA, &raw) ||
	    j36_vchr_mv(raw) < 4600) {
		ret = -EAGAIN;
		goto out;
	}
	j36_bc11_run(p);
	/* An open pair can look like an SDP. Wait for a real USB data
	 * session before assigning the PC rating, especially on boards
	 * where the DC inlet also raises OTG VBUS. */
	if (p->bc11_type == POWER_SUPPLY_USB_TYPE_SDP) {
		p->bc11_type = POWER_SUPPLY_USB_TYPE_UNKNOWN;
		p->bc11_limit_ma = 0;
	}
	if (j36_charger_online(p, NULL) != 1 || j36_drvvbus_asserted(p))
		j36_bc11_forget(p);
	if (!p->bc11_done)
		ret = -EAGAIN;
out:
	mutex_unlock(&j36_source_lock);
	return ret;
}
EXPORT_SYMBOL_GPL(j36_pmic_usb_source);

/* CHRDET is shared with the DC inlet. Once a host established a data
 * link, sample the comparator directly so a replug between gauge polls
 * can retire the old session. The gadget worker calls this in process context. */
int j36_pmic_usb_charger_present(void)
{
	struct j36_pmic *p;
	int online = -ENODATA;

	if (!mutex_trylock(&j36_source_lock))
		return -EAGAIN;
	p = READ_ONCE(j36_pmic_singleton);
	if (p && j36_drvvbus_level(p) == 0)
		online = j36_charger_online(p, NULL);
	mutex_unlock(&j36_source_lock);
	return online;
}
EXPORT_SYMBOL_GPL(j36_pmic_usb_charger_present);

/* MUSB reports every 100 ms. A stopped or rebound controller cannot
 * identify the connector on a subsequent charger attachment. */
static bool j36_otg_report_fresh(struct j36_pmic *p)
{
	return time_before(jiffies, p->otg_vbus_sample + msecs_to_jiffies(1500));
}

static enum j36_source_kind j36_power_source(struct j36_pmic *p, int online,
					     bool sourcing, int vchr_mv)
{
	if (dc_only && !sourcing && j36_otg_report_fresh(p)) {
		if (p->otg_data)
			return J36_SOURCE_USB_DATA;
		/* A powered OTG rail identifies no USB port type. With CHRDET
		 * high as well, either inlet could be supplying the board. */
		if (p->otg_vbus_known && p->otg_source)
			return online == 0 ? J36_SOURCE_OTG : J36_SOURCE_EXTERNAL;
	}
	if (online < 0)
		return J36_SOURCE_UNKNOWN;
	if (!online)
		return J36_SOURCE_BATTERY;
	if (dc_only) {
		/* The J36 can assert CHRDET from its own load switch at pack
		 * voltage. Independent DC measured 4.89 V or more in that state. */
		if (sourcing && vchr_veto) {
			if (vchr_mv < 0)
				return J36_SOURCE_UNKNOWN;
			if (vchr_mv < J36_VCHR_CHARGER_MIN_MV)
				return J36_SOURCE_BATTERY;
		}
		return J36_SOURCE_DC;
	}
	if (p->otg_data || (p->otg_source && p->bc11_type != POWER_SUPPLY_USB_TYPE_UNKNOWN))
		return J36_SOURCE_OTG;
	if (p->otg_vbus_known && !p->otg_source && !chrin_shared)
		return J36_SOURCE_DC;
	return J36_SOURCE_EXTERNAL;
}

/* Twenty polls, which at the one-second default is one line per twenty seconds
 * -- slow enough to be free, fast enough that a plug event is never more than a
 * third of a minute from its first confirmation. */
#define J36_CHARGING_LINE_EVERY		20

/*
 * ══ IS IT CHARGING? ══
 *
 * Three numbers, roughly every twenty polls, on one line, and the reason it is
 * three:
 *
 *   CS_DET is not the answer.  It is an instantaneous comparator on a current
 *     source that HWCV and the CSDAC ramp are actively modulating, so a snapshot
 *     catching it low says nothing; on MVII it read 0 and 1 alternately on a
 *     board that was drawing a steady half-amp.
 *
 *   pack mA is the shunt pair -- ISENSE minus BATSNS over R_SENSE -- and a fixed
 *     offset between the two channels would read as a constant phantom current
 *     that looks exactly like a charge.  A positive number here is not by itself
 *     proof of anything.
 *
 *   VBAT is the one that cannot be faked.  A cell that is taking charge climbs.
 *     If this number rises over a couple of minutes the board is charging
 *     whatever the other two say, and if it falls it is not.
 *
 * Printed on BOTH paths, cable in and cable out -- which here is one call site
 * taking `online` as an argument rather than MVII's two, because this poll has a
 * single trunk -- because the cable-out reading is the CONTROL: ~0 mA with no
 * VBUS means the shunt pair is honest, and the same ~500 mA with no VBUS means it
 * is an offset and the "charge current" is fiction.  MVII's first version of this
 * line only printed with a cable in, which is exactly the half of the experiment
 * that cannot distinguish the two.
 *
 * dev_info and not dev_dbg: this is the line someone reads back off a serial
 * console or out of dmesg on a board that will not charge, and a diagnostic that
 * needs a rebuild to turn on is a diagnostic nobody has when they need it.  At
 * one line per twenty seconds it costs the ring buffer nothing.
 */
static void j36_charging_line(struct j36_pmic *p, int online, int chrdet,
			      bool sourcing, int vchr_mv, int ma, bool ma_valid,
			      int bat_mv)
{
	char pack_buf[16], vbat_buf[16], vchr_buf[16], level_buf[16];
	const char *pack, *vbat, *vchr, *level;
	u32 con2;
	int cs_det;

	if (++p->poll_kicks % J36_CHARGING_LINE_EVERY)
		return;

	cs_det = j36_pmic_read(p, J36_CHR_CON2, &con2) == 0
		 ? !!(con2 & J36_CHR_CON2_CS_DET) : -1;

	if (ma_valid) {
		scnprintf(pack_buf, sizeof(pack_buf), "%d mA", ma);
		pack = pack_buf;
	} else {
		pack = "(no sample)";
	}

	if (bat_mv > 0) {
		scnprintf(vbat_buf, sizeof(vbat_buf), "%d mV", bat_mv);
		vbat = vbat_buf;
	} else {
		vbat = "(no sample)";
	}

	if (vchr_mv >= 0) {
		scnprintf(vchr_buf, sizeof(vchr_buf), "%d mV", vchr_mv);
		vchr = vchr_buf;
	} else {
		vchr = "(no sample)";
	}

	if (p->soc_dep >= 0) {
		scnprintf(level_buf, sizeof(level_buf), "%d%%",
			  100 - p->soc_dep);
		level = level_buf;
	} else {
		level = "(unseeded)";
	}

	/*
	 * VBUS is what this driver concluded; CHRDET is the raw bit and what the
	 * charger was armed on.  They differ exactly when the veto is holding, and
	 * printing both is what makes that visible without turning anything on.
	 *
	 * VCHR beside VBAT is the pair that answers the remaining hardware
	 * question, and it is worth knowing what to look for.  Cable OUT with
	 * src=1: the two within a couple of hundred millivolts means the port's
	 * 5 V is a switch from the pack and the veto has the measurement it needs;
	 * VCHR a volt clear of VBAT means it is a true boost, no measurement here
	 * can tell that from a charger, and the port has to stand down instead --
	 * j36_mt6592_usb_phy vbus=-1.  Cable IN, either way, VCHR is the charger.
	 */
	/*
	 * The level is on this line because the line is the only place the three
	 * numbers that produce it appear together.  A gauge reading 0% is one of
	 * two quite different faults -- a pack the driver believes is empty, or a
	 * VBAT it is reading wrong -- and "level 0% VBAT 3400 mV" separates them
	 * from "level 0% VBAT 3800 mV" without any further instrumentation.
	 */
	dev_info(p->dev,
		 "charging: VBUS=%d CHRDET=%d src=%d VCHR %s CS_DET=%s pack %s VBAT %s level %s\n",
		 online ? 1 : 0, chrdet ? 1 : 0, sourcing ? 1 : 0, vchr,
		 cs_det < 0 ? "?" : (cs_det ? "1" : "0"), pack, vbat, level);
}

/*
 * One poll.  Everything in here runs in order and blocks where it needs to.
 *
 * BATSNS and ISENSE are converted BACK TO BACK, and that is the whole of the
 * pairing rule: the shunt delta is its own filtered quantity, differenced first
 * and filtered after, because the common mode both channels share is exactly what
 * moves on this board.  Subtracting two independently filtered channels is only
 * equal to filtering the differences when the rail is stationary, and here a cable
 * going in shifts both by hundreds of counts at once.
 */
static int j36_ensure_running_power(struct j36_pmic *p);

static void j36_pmic_poll(struct work_struct *work)
{
	struct j36_pmic *p = container_of(to_delayed_work(work),
					  struct j36_pmic, poll_work);
	struct j36_pub pub;
	unsigned long flags;
	int online, chrdet, bat_raw = 0, isense_raw = 0, vchr_raw = 0;
	int bat_mv = -1, ocv_mv = -1, ma = 0, vchr_mv = -1, bat_now_mv = -1;
	bool ma_valid = false;
	bool running_power;
	bool vchr_valid, bat_valid, pair_valid, sourcing;
	bool dedicated_dc = dc_only && !chrin_shared;
	bool held_off;
	bool changed;
	u32 con0 = 0;

	if (READ_ONCE(p->shutting_down))
		return;
	mutex_lock(&j36_source_lock);
	if (!j36_pwrap_up(p)) {
		dev_warn_once(p->dev, "pwrap is not up; nothing can be read yet\n");
		goto again;
	}

	running_power = !j36_ensure_running_power(p);
	if (!running_power)
		dev_warn_ratelimited(p->dev, "could not verify battery power handoff\n");
	j36_hw_ocv_prime(p);
	if (!p->rtc_soc_loaded) {
		int saved = j36_rtc_soc_read(p);

		if (saved >= 0) {
			p->rtc_soc = saved;
			p->rtc_soc_loaded = true;
		}
	}

	online = j36_charger_online(p, &con0);
	/* The comparator is sufficient for the indicator before ADC/gauge data. */
	if (online >= 0 && !j36_drvvbus_asserted(p))
		j36_charge_led(p, online ? (p->pub.status == POWER_SUPPLY_STATUS_FULL ? 2 : 0) : 1);
	if (online < 0) {
		int mv = -1;
		int pct = -1;

		/* A failed cable-detect read must not suppress battery telemetry.
		 * Keep charger controls untouched until CHRDET is readable. */
		dev_warn_once(p->dev, "CHRDET unreadable; sampling battery independently\n");
		if (!j36_adc_convert(p, J36_ADC_BATSNS_CHANNEL,
				     J36_ADC_BATSNS_DATA, &bat_raw)) {
			mv = j36_sense_mv(bat_raw);
			if (mv < J36_HW_OCV_MIN_MV || mv > J36_HW_OCV_MAX_MV)
				mv = -1;
		}
		if (mv > 0) {
			j36_ring_push(&p->batsns, bat_raw);
			mv = j36_sense_mv(p->batsns.median);
		}
		pct = j36_gauge_percent(p, -1, mv, 0, false, mv > 0, &ocv_mv);
		spin_lock_irqsave(&p->lock, flags);
		p->pub.online = -1;
		p->pub.status = POWER_SUPPLY_STATUS_UNKNOWN;
		p->pub.current_valid = false;
		p->pub.usb_type = POWER_SUPPLY_USB_TYPE_UNKNOWN;
		p->pub.source = j36_power_source(p, -1, j36_drvvbus_asserted(p), -1);
		p->pub.charger_uv = -1;
		p->pub.input_limit_ua = -1;
		p->pub.charge_step_ua = -1;
		if (mv > 0)
			p->pub.voltage_uv = mv * 1000;
		if (pct >= 0)
			p->pub.capacity = pct;
		if (ocv_mv > 0)
			p->pub.ocv_uv = ocv_mv * 1000;
		spin_unlock_irqrestore(&p->lock, flags);
		goto again;
	}

	/*
	 * WHAT THE ARM GETS, TAKEN BEFORE THE VETO BELOW CAN MOVE `online'.
	 *
	 * The veto decides what this board REPORTS about the cable, and `chrdet'
	 * is the raw bit kept aside for everything that acts on it instead.  The
	 * arm still starts from this copy; the one state where it is allowed to
	 * be overruled is assembled at the call site and nowhere near here, so
	 * every other consumer of `chrdet' -- and every path taken with the
	 * DRVVBUS pad down -- sees exactly the bit the hardware set, exactly as
	 * it did before any of this existed.
	 */
	chrdet = online;

	sourcing = j36_drvvbus_asserted(p);
	/* CHRDET describes the charge inlet. OTG observations are updated
	 * by the independent PHY VBUS comparator in j36_pmic_usb_source(). */

	/*
	 * MEASURE THE INPUT EVERY POLL, not only when CHRDET has already agreed
	 * there is something to measure.  Gating the conversion on `online' made
	 * the two agree by construction: the only reading ever taken was one
	 * taken because the bit was set, so a bit that could not fall had nothing
	 * to fall against.  A conversion costs one AUXADC channel a second.
	 */
	vchr_valid = !j36_adc_convert(p, J36_ADC_VCHR_CHANNEL, J36_ADC_VCHR_DATA,
				      &vchr_raw);
	if (vchr_valid)
		vchr_mv = j36_vchr_mv(vchr_raw);

	/*
	 * The sense pair, converted HERE rather than after the plug edge because
	 * the veto below needs the pack voltage to set its bar with.  Only the
	 * ring pushes still wait for the edge; the conversions themselves are the
	 * same two either way, in the same order, with nothing between them --
	 * which is the rule that matters, and the block comment above this
	 * function says why.  The short circuit is kept: a BATSNS that would not
	 * convert makes the difference meaningless, so ISENSE is not asked for.
	 */
	bat_valid = !j36_adc_convert(p, J36_ADC_BATSNS_CHANNEL,
				     J36_ADC_BATSNS_DATA, &bat_raw);
	pair_valid = bat_valid &&
		     !j36_adc_convert(p, J36_ADC_ISENSE_CHANNEL,
				      J36_ADC_ISENSE_DATA, &isense_raw);
	if (bat_valid) {
		bat_now_mv = j36_sense_mv(bat_raw);
		bat_valid = bat_now_mv >= J36_HW_OCV_MIN_MV &&
			    bat_now_mv <= J36_HW_OCV_MAX_MV;
		if (!bat_valid)
			bat_now_mv = -1;
	}
	pair_valid = pair_valid && bat_valid &&
		     abs(j36_sense_ma(isense_raw - bat_raw)) <= 5000;

	if (!dedicated_dc && vchr_veto && online == 1 && vchr_valid) {
		/*
		 * The bar, and which of the two it is.  While DRVVBUS is up this
		 * board is a candidate owner of the pin, so "not zero" stops
		 * being evidence of a charger and "above the pack" takes over;
		 * with the pad down nothing here has changed from the fixed
		 * threshold, which keeps the charge path that already works
		 * untouched.  The unfiltered sample is deliberate -- the ring
		 * median lags a plug by up to five polls and this is a decision
		 * about the edge itself.
		 */
		int bar = J36_VCHR_ABSENT_MV;

		/*
		 * A BATSNS that would not convert used to leave the bar at 3000
		 * mV while the pad was up -- which is the one value our own
		 * switch clears, so a failed conversion un-vetoed the port.  The
		 * pad being up is enough to know the pin has an owner, so the
		 * charger-class floor stands whether or not the pack was read.
		 */
		if (sourcing)
			bar = bat_now_mv > 0
			      ? clamp(bat_now_mv + J36_VCHR_OVER_VBAT_MV,
				      J36_VCHR_CHARGER_MIN_MV,
				      J36_VCHR_CHARGER_MAX_MV)
			      : J36_VCHR_CHARGER_MIN_MV;

		/*
		 * Hysteresis, and it is on the way OUT of the veto rather than
		 * into it.  The two populations this separates are nearly a volt
		 * apart, so nothing sane sits on the line -- but a tired charger
		 * sagging under load can, and a decision that flapped once a
		 * second would not merely flicker the icon.  Each flap is a plug
		 * edge, and a plug edge forgets all three median rings and re-runs
		 * BC1.2, so the current reading would never survive long enough to
		 * mean anything.  One margin's worth of stickiness costs a second
		 * of latency on a genuine plug and removes the failure entirely.
		 */
		if (vchr_mv < bar + (p->vchr_vetoed ? J36_VCHR_VETO_HYST_MV : 0)) {
			online = 0;
			if (!p->vchr_vetoed) {
				p->vchr_vetoed = true;
				/* All four CHR_CON0 comparators, because they
				 * share the word this driver writes and the ADC
				 * does not: if the detects disagree with the
				 * millivolts, the word is the suspect and this
				 * line is where that shows.  The parameter is
				 * named because this line is also what a wrong
				 * divider looks like, and the reader needs to
				 * know there is a way to answer that without a
				 * rebuild. */
				dev_warn(p->dev,
					 "CHRDET says a charger but the input measures %d mV against a %d mV bar%s: treating the cable as out (CHR_CON0=%04x ldo=%d chrdet=%d lv=%d hv=%d); with the pad up this also takes the charge path down, so it cannot sink the port -- if a meter disagrees set vchr_veto=0\n",
					 vchr_mv, bar,
					 bar > J36_VCHR_ABSENT_MV
					 ? " raised to the charger class because DRVVBUS is up and this board can be feeding its own charger input"
					 : "",
					 con0,
					 !!(con0 & J36_CHR_CON0_LDO_DET),
					 !!(con0 & J36_CHR_CON0_CHRDET),
					 !!(con0 & J36_CHR_CON0_VCDT_LV_DET),
					 !!(con0 & J36_CHR_CON0_VCDT_HV_DET));
			}
		} else {
			p->vchr_vetoed = false;
		}
	} else if (!dedicated_dc && vchr_veto && online == 1 && sourcing) {
		/*
		 * ── A CONVERSION THAT DID NOT HAPPEN IS NOT A MEASUREMENT ──
		 *
		 * The arm below does a different amount of pwrap traffic in its
		 * two states, and VCHR is the first channel converted on the next
		 * poll.  So the poll after the charge path moves is the poll most
		 * likely to lose its conversion -- and falling into the `else'
		 * for a lost conversion CLEARED the veto, which armed the path,
		 * which made the poll after that the likely one to lose its
		 * conversion.  That is the whole oscillator, and it needed no
		 * millivolts to run: an ADC that answers every other poll is
		 * enough on its own.
		 *
		 * With the pad up, the previous verdict is the only evidence
		 * there is about a pin this board is itself driving, so it is
		 * held rather than discarded.  With the pad down the branch does
		 * not apply and a missing sample still means "believe CHRDET",
		 * which is the conservative direction there.
		 */
		if (p->vchr_vetoed)
			online = 0;
	} else {
		p->vchr_vetoed = false;
	}

	/* The J36 has a dedicated DC inlet. Only boards explicitly configured
	 * with shared CHRIN need the OTG input interlock. Never let a stale
	 * observation veto a subsequent charge-only connection. */
	if (dc_only && chrin_shared && !sourcing &&
	    (p->otg_data || (p->otg_vbus_known && p->otg_source)) &&
	    j36_otg_report_fresh(p))
		online = 0;

	/*
	 * THE PLUG EDGE.  Everything filtered is about a supply topology that has
	 * just changed, so all three rings are forgotten rather than allowed to
	 * average across the event -- a median that straddles a plug is a number
	 * about neither side of it.
	 */
	if (p->online != online) {
		bool classified = online && p->bc11_done && !sourcing &&
			(p->otg_source || (p->online < 0 && bc11_boot &&
			 vchr_valid && vchr_mv >= 4600));

		p->online = online;
		dev_info(p->dev, "power source transition: %s, retained SOC=%d%%, cell=%d mV\n",
			 online ? "external input" : "battery",
			 p->soc_dep >= 0 ? 100 - p->soc_dep : -1, bat_now_mv);
		j36_ring_forget(&p->batsns);
		j36_ring_forget(&p->vchr);
		j36_ring_forget(&p->delta);
		if (!classified)
			j36_bc11_forget(p);
		p->input_step_code = J36_CHR_CON4_CS_VTH_DEFAULT;
		p->input_good_polls = 0;
		p->soc_slew = ktime_get();
		p->soc_car_time = 0;
		p->soc_car_base = -1;
		p->soc_car = 0;
	}

	/* A host role owns D+/D- and may keep CHRDET high through its boost.
	 * Never carry a previous peripheral's advertised rating into it. */
	if (sourcing || (!dc_only && !online))
		p->otg_data = false;
	if (sourcing)
		p->otg_vbus_known = false;
	if (sourcing && p->otg_source) {
		p->otg_source = false;
		if (!dc_only) {
			j36_bc11_forget(p);
			p->input_step_code = max_t(u32, p->input_step_code,
							  J36_CHR_CON4_CS_VTH_DEFAULT);
			p->input_good_polls = 0;
		}
	}

	/* Pushed here rather than where they were converted, so the plug-edge
	 * block above cannot forget the very samples that detected the edge.  The
	 * conversions already happened either way; only the rings are conditional,
	 * and VCHR's is conditional on the cable because a ring of open-pin
	 * readings would be a median about something that is not there. */
	if (bat_valid)
		j36_ring_push(&p->batsns, bat_raw);
	if (pair_valid)
		j36_ring_push(&p->delta, isense_raw - bat_raw);
	if (vchr_valid && online)
		j36_ring_push(&p->vchr, vchr_raw);

	if (p->batsns.valid)
		bat_mv = j36_sense_mv(p->batsns.median);
	if (pair_valid && p->delta.valid && p->delta.n >= 3) {
		ma = j36_sense_ma(p->delta.median);
		ma_valid = online == 1;
	}

	if (bat_valid && p->batsns.n >= J36_ADC_MEDIAN)
		j36_ladder_advance(p, online, bat_mv, ma, ma_valid);

	pub.online = online;
	pub.capacity = j36_gauge_percent(p, online, bat_mv, ma, ma_valid,
					 bat_valid, &ocv_mv);
	/* Never persist a transient or missing ADC sample. Save only changes
	 * to an established gauge, including while parked in charging mode. */
	if (p->rtc_soc_loaded && p->soc_dep >= 0 && bat_valid &&
	    p->batsns.n >= J36_ADC_MEDIAN &&
	    ocv_mv > 0 && pub.capacity >= 0 && pub.capacity <= 100 &&
	    pub.capacity != p->rtc_soc &&
	    (!online || ma_valid || p->charge_full)) {
		if (!j36_rtc_soc_save(p, pub.capacity))
			p->rtc_soc = pub.capacity;
	}
	pub.status = j36_gauge_status(p, online, ma, ma_valid);
	pub.voltage_uv = bat_mv > 0 ? bat_mv * 1000 : -1;
	pub.ocv_uv = ocv_mv > 0 ? ocv_mv * 1000 : -1;
	pub.current_ua = ma * 1000;
	pub.current_valid = ma_valid;
	pub.charger_uv = (online && p->vchr.valid)
			 ? j36_vchr_mv(p->vchr.median) * 1000 : -1;
	pub.cv_uv = j36_charger_cv_uv(p);
	pub.usb_type = online ? p->bc11_type : POWER_SUPPLY_USB_TYPE_UNKNOWN;
	pub.source = j36_power_source(p, online, sourcing, vchr_mv);
	pub.input_limit_ua = online && p->bc11_limit_ma > 0 ?
		 p->bc11_limit_ma * 1000 : -1;

	/*
	 * ══ AND THE ONE CASE WHERE THE VETO MUST REACH THE ARM ══
	 *
	 * `chrdet' and not `online' everywhere else: the veto moves what this
	 * board SAYS about the cable and not what it does about it, and the
	 * paragraph at the top of this file is the safety argument for that.
	 *
	 * There is exactly one state it has to give ground on, and it is not a
	 * cosmetic one.  CHRIN is on the OTG port's net.  When DRVVBUS is up and
	 * the input measures at the pack rather than above it, the supply the
	 * charger is arming against IS THE PORT'S OWN 5 V -- so CHR_EN and
	 * CSDAC_EN put the CSDAC on the far end of our own load switch and it
	 * pulls current back out of the net the port is supposed to be sourcing,
	 * up to CS_VTH, for the whole uptime.  That is a loop out of the pack,
	 * through the switch, into the charger and back into the pack: it
	 * charges nothing, and what it costs is the port's entire current
	 * headroom.
	 *
	 * WHICH IS WHY HUBS STOPPED WORKING AND A MOUSE DID NOT.  A low-speed
	 * mouse asks for tens of milliamps and fits in what is left.  A hub has
	 * to bring up its own regulator and the bulk capacitance behind every
	 * downstream socket, against a rail already clamped at VBAT by a current
	 * sink that will pull it lower rather than give way -- so it never
	 * reaches its UVLO and never turns on.  Before this driver started
	 * arming off the raw bit, the port sourced into nothing else and the
	 * same hubs came up.
	 *
	 * So the arm is held off, and ONLY here: the pad is up, CHRDET is set,
	 * and the measurement says the thing on the pin is not above the pack.
	 * A real charger clears the pack by a volt and a half and is armed
	 * exactly as before; with the pad down or no drvvbus-pad in the DT
	 * nothing on this path can fire at all; and vchr_veto=0 still takes the
	 * whole mechanism out, which now restores the charging behaviour as well
	 * as the report.  That is a narrower door than "a board that will not
	 * charge" -- but it is a door, where before there was none, and it is
	 * open only while this board is feeding its own charger input.
	 */
	/* Never arm against our own boost when the ADC cannot establish
	 * an independent supply. A missing conversion is not proof of DC. */
	held_off = !dedicated_dc && chrdet && sourcing && (!vchr_valid || p->vchr_vetoed || !online);
	if (held_off == p->chr_held_off) {
		p->chr_holdoff_run = 0;
	} else if (held_off || ++p->chr_holdoff_run >= J36_CHR_HOLDOFF_POLLS) {
		p->chr_holdoff_run = 0;
		p->chr_held_off = held_off;
		if (held_off)
			dev_info(p->dev,
				 "charge path off: the only supply on CHRIN is this port's own DRVVBUS, and a charger armed against it would sink the 5 V the port is sourcing -- a hub cannot start into that\n");
		else
			dev_info(p->dev,
				 "charge path on: the input has cleared the charger bar for %u polls running, so there is a real supply on CHRIN to charge from\n",
				 J36_CHR_HOLDOFF_POLLS);
	}

	/* BC1.2 and ADC work can span a physical cable removal. Re-read the
	 * live comparator before touching the charging controls. */
	if (running_power && !j36_pmic_read(p, J36_CHR_CON0, &con0)) {
		bool charge_input;

		chrdet = !!(con0 & J36_CHR_CON0_CHRDET);
		charge_input = chrdet && (dedicated_dc || (online && !p->chr_held_off));
		j36_charge_input_step(p, charge_input, vchr_valid, vchr_mv);
		j36_charger_arm(p, charge_input);
	} else if (!running_power && charge && chrdet) {
		/* Preserve an inherited active charger during a transient RTC error. */
		u32 watchdog;

		if (!j36_pmic_read(p, J36_CHR_CON13, &watchdog) &&
		    (watchdog & J36_CHR_CON13_CHRWDT_EN))
			j36_pmic_write(p, J36_CHR_CON13, watchdog | J36_CHR_CON13_CHRWDT_WR);
	}

	/* AFTER the arm, not before: charge_step_ma is read back out of CHR_CON4
	 * inside it, so sampling it above would publish the previous second's
	 * setting -- and on the first poll after a plug, that is the value from
	 * before the cable arrived. */
	pub.charge_step_ua = p->charge_step_ma > 0 ? p->charge_step_ma * 1000 : -1;

	j36_charging_line(p, online, chrdet, sourcing, vchr_mv, ma, ma_valid,
			  bat_mv);

	/* Only the fields a consumer would redraw for.  A uevent per second per
	 * microamp of ADC noise would wake the Diamond dashboard sixty times more often than it
	 * has anything to show. */
	spin_lock_irqsave(&p->lock, flags);
	changed = p->pub.status != pub.status ||
		  p->pub.online != pub.online ||
		  p->pub.capacity != pub.capacity ||
		  p->pub.source != pub.source ||
		  p->pub.usb_type != pub.usb_type ||
		  p->pub.input_limit_ua != pub.input_limit_ua;
	p->pub = pub;
	spin_unlock_irqrestore(&p->lock, flags);
	/* A separate DC input is valid while OTG hosts, provided its voltage
	 * corroborates CHRDET. Never show blue on an unknown gauge. */
	if (chrdet && (!sourcing || (online && !p->chr_held_off)))
		j36_charge_led(p, pub.status == POWER_SUPPLY_STATUS_FULL ? 2 : 0);
	else
		j36_charge_led(p, 1);

	if (changed) {
		power_supply_changed(p->battery);
		power_supply_changed(p->usb);
	}

again:
	mutex_unlock(&j36_source_lock);
	if (!READ_ONCE(p->shutting_down))
		schedule_delayed_work(&p->poll_work, msecs_to_jiffies(p->poll_ms));
}

/* ══════════════════════════════════════════════════════════════════════════
 * THE TWO POWER SUPPLIES
 * ══════════════════════════════════════════════════════════════════════════ */

/*
 * The name is `battery', literally, and it is load-bearing twice over: the Diamond dashboard
 * scans /sys/class/power_supply for a supply whose type is "Battery" and does not
 * care what it is called, but the rootfs's batt_led.service opens
 * /sys/class/power_supply/battery/capacity by path and cares about nothing else.
 * One name answers both, which is why batt_led.service no longer has to be masked.
 *
 * POWER_SUPPLY_PROP_PRESENT is deliberately absent.  Presence is not decidable on
 * this board: VBAT is VSYS, there is no power-path FET, and every candidate bit --
 * BATON, CS_DET -- was checked and decides something else.  A property that would
 * have to guess is worse than one that is not there, because a consumer can see
 * that it is not there.
 */
static enum power_supply_property j36_battery_props[] = {
	POWER_SUPPLY_PROP_STATUS,
	POWER_SUPPLY_PROP_TECHNOLOGY,
	POWER_SUPPLY_PROP_CAPACITY,
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
	POWER_SUPPLY_PROP_VOLTAGE_OCV,
	POWER_SUPPLY_PROP_CURRENT_NOW,
	POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE,
	/*
	 * What CHR_CON4's CS_VTH field is really set to, read back rather than
	 * inferred.  It is on the BATTERY and not on the usb supply on purpose,
	 * and the pair is worth reading together: usb/current_max is what the
	 * PORT licensed after BC1.2, battery/constant_charge_current is what the
	 * charger was then programmed to ask for.  They differ whenever the
	 * table has no exact step -- a 500 mA SDP becomes the 450 mA step -- and
	 * a board that charges slower than the wall should allow is that gap.
	 */
	POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT,
	POWER_SUPPLY_PROP_CHARGE_FULL_DESIGN,
	POWER_SUPPLY_PROP_ENERGY_FULL_DESIGN,
};

static enum power_supply_property j36_usb_props[] = {
	POWER_SUPPLY_PROP_ONLINE,
	POWER_SUPPLY_PROP_USB_TYPE,
	POWER_SUPPLY_PROP_CURRENT_MAX,
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
};

static int j36_battery_get_property(struct power_supply *psy,
				    enum power_supply_property psp,
				    union power_supply_propval *val)
{
	struct j36_pmic *p = power_supply_get_drvdata(psy);
	struct j36_pub pub;
	unsigned long flags;

	spin_lock_irqsave(&p->lock, flags);
	pub = p->pub;
	spin_unlock_irqrestore(&p->lock, flags);

	switch (psp) {
	case POWER_SUPPLY_PROP_STATUS:
		val->intval = pub.status;
		return 0;
	case POWER_SUPPLY_PROP_TECHNOLOGY:
		val->intval = POWER_SUPPLY_TECHNOLOGY_LIPO;
		return 0;
	case POWER_SUPPLY_PROP_CAPACITY:
		if (pub.capacity < 0)
			return -ENODATA;
		val->intval = pub.capacity;
		return 0;
	case POWER_SUPPLY_PROP_VOLTAGE_NOW:
		if (pub.voltage_uv < 0)
			return -ENODATA;
		val->intval = pub.voltage_uv;
		return 0;
	case POWER_SUPPLY_PROP_VOLTAGE_OCV:
		if (pub.ocv_uv < 0)
			return -ENODATA;
		val->intval = pub.ocv_uv;
		return 0;
	case POWER_SUPPLY_PROP_CURRENT_NOW:
		if (!pub.current_valid)
			return -ENODATA;
		val->intval = pub.current_ua;
		return 0;
	case POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE:
		if (pub.cv_uv < 0)
			return -ENODATA;
		val->intval = pub.cv_uv;
		return 0;
	case POWER_SUPPLY_PROP_CONSTANT_CHARGE_CURRENT:
		if (pub.charge_step_ua < 0)
			return -ENODATA;
		val->intval = pub.charge_step_ua;
		return 0;
	case POWER_SUPPLY_PROP_ENERGY_FULL_DESIGN:
		val->intval = J36_BATT_CAPACITY_MAH * J36_BATT_NOMINAL_MV;
		return 0;
	case POWER_SUPPLY_PROP_CHARGE_FULL_DESIGN:
		val->intval = J36_BATT_CAPACITY_MAH * 1000;
		return 0;
	default:
		return -EINVAL;
	}
}

static int j36_usb_get_property(struct power_supply *psy,
				enum power_supply_property psp,
				union power_supply_propval *val)
{
	struct j36_pmic *p = power_supply_get_drvdata(psy);
	struct j36_pub pub;
	unsigned long flags;

	spin_lock_irqsave(&p->lock, flags);
	pub = p->pub;
	spin_unlock_irqrestore(&p->lock, flags);

	switch (psp) {
	case POWER_SUPPLY_PROP_ONLINE:
		/* CHRDET, not the classifier: a cable is online the moment the
		 * comparator says so, six hundred milliseconds before BC1.2 has
		 * anything to report. */
		if (pub.online < 0)
			return -ENODATA;
		val->intval = pub.online;
		return 0;
	case POWER_SUPPLY_PROP_USB_TYPE:
		val->intval = pub.usb_type;
		return 0;
	case POWER_SUPPLY_PROP_CURRENT_MAX:
		if (pub.input_limit_ua < 0)
			return -ENODATA;
		val->intval = pub.input_limit_ua;
		return 0;
	case POWER_SUPPLY_PROP_VOLTAGE_NOW:
		if (pub.charger_uv < 0)
			return -ENODATA;
		val->intval = pub.charger_uv;
		return 0;
	default:
		return -EINVAL;
	}
}

/*
 * The one writable property, and the only place anything outside this driver can
 * move a charger register.  See j36_charger_cv_set for what it refuses and why.
 */
static int j36_battery_set_property(struct power_supply *psy,
				    enum power_supply_property psp,
				    const union power_supply_propval *val)
{
	struct j36_pmic *p = power_supply_get_drvdata(psy);

	switch (psp) {
	case POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE:
		return j36_charger_cv_set(p, val->intval);
	default:
		return -EINVAL;
	}
}

static int j36_battery_property_is_writeable(struct power_supply *psy,
					     enum power_supply_property psp)
{
	return psp == POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE;
}

static const struct power_supply_desc j36_battery_desc = {
	.name = "battery",
	.type = POWER_SUPPLY_TYPE_BATTERY,
	.properties = j36_battery_props,
	.num_properties = ARRAY_SIZE(j36_battery_props),
	.get_property = j36_battery_get_property,
	.set_property = j36_battery_set_property,
	.property_is_writeable = j36_battery_property_is_writeable,
};

/* ══════════════════════════════════════════════════════════════════════════
 * usb/vbus_sourcing -- WHICH PORT IS DOING WHAT
 * ══════════════════════════════════════════════════════════════════════════ */

/*
 * THE PAD, PUBLISHED, AND NOTHING READ INTO IT.
 *
 * This attribute was added when `online' had two ways of being zero that meant
 * opposite things: CHRDET clear, which is "nothing is plugged in", or
 * j36_charger_online() short-circuiting on the DRVVBUS interlock, which was
 * "something IS plugged in and this board is feeding it".  From userspace those
 * were the same zero, and the second one on a board with a charger in it read as a
 * driver that could not see a cable.
 *
 * The second zero is gone: sourcing 5 V no longer short-circuits anything unless
 * chrin_shared is set, and `online' is now the comparator judged against a
 * measurement of the same pin rather than either of those two things.
 *
 * What is left is worth publishing as its own fact, and it is a fact with teeth on
 * this board: 1 means the OTG port is being fed from here, which is what makes a
 * bus-powered stick or a mouse work AND is what puts a supply on the pin CHRDET
 * watches.  Reading it beside battery/status is how "charging" and "the board is
 * driving its own input" stop being indistinguishable from userspace.
 *
 * Read live rather than cached: the pad is the ground truth, the read is three
 * register reads with no side effects, and a cached copy could only ever be a poll
 * interval out of date in the direction that matters.
 *
 * -1 also covers a pad whose mux or direction has not been set to GPIO output.
 */
static ssize_t vbus_sourcing_show(struct device *dev,
				  struct device_attribute *attr, char *buf)
{
	struct power_supply *psy = dev_get_drvdata(dev);
	struct j36_pmic *p = power_supply_get_drvdata(psy);

	return sysfs_emit(buf, "%d\n", j36_drvvbus_level(p));
}
static DEVICE_ATTR_RO(vbus_sourcing);

/* Live, read-only CHRDET for the charger-only path. When OTG is sourcing,
 * use the validated supply state to avoid mistaking its own boost for DC. */
static ssize_t charger_present_show(struct device *dev,
				    struct device_attribute *attr, char *buf)
{
	struct power_supply *psy = dev_get_drvdata(dev);
	struct j36_pmic *p = power_supply_get_drvdata(psy);
	int online;

	online = j36_drvvbus_asserted(p) ? READ_ONCE(p->pub.online) :
		j36_charger_online(p, NULL);

	if (online < 0)
		return -EAGAIN;
	return sysfs_emit(buf, "%d\n", online);
}
static DEVICE_ATTR_RO(charger_present);

/* An OTG controller observation, independent of the PMIC's CHRDET. */
static ssize_t otg_vbus_present_show(struct device *dev,
				    struct device_attribute *attr, char *buf)
{
	struct power_supply *psy = dev_get_drvdata(dev);
	struct j36_pmic *p = power_supply_get_drvdata(psy);
	int present = -1;

	mutex_lock(&j36_source_lock);
	if (p->otg_vbus_known && j36_drvvbus_level(p) == 0 && j36_otg_report_fresh(p))
		present = p->otg_source;
	mutex_unlock(&j36_source_lock);
	if (present < 0)
		return -EAGAIN;
	return sysfs_emit(buf, "%d\n", present);
}
static DEVICE_ATTR_RO(otg_vbus_present);

/* MT6323_CHRSTATUS (0x0142), active-low PWRKEY debounce, as in mtk-pmic-keys. */
#define J36_CHRSTATUS 0x0142
#define J36_CHRSTATUS_PWRKEY_RELEASED BIT(1)

static ssize_t power_key_pressed_show(struct device *dev,
                                       struct device_attribute *attr, char *buf)
{
    struct power_supply *psy = dev_get_drvdata(dev);
    struct j36_pmic *p = power_supply_get_drvdata(psy);
    u32 value;
    int ret = j36_pmic_read(p, J36_CHRSTATUS, &value);
    if (ret)
        return ret;
    return sysfs_emit(buf, "%d\n", !(value & J36_CHRSTATUS_PWRKEY_RELEASED));
}
static DEVICE_ATTR_RO(power_key_pressed);

static ssize_t source_kind_show(struct device *dev,
				struct device_attribute *attr, char *buf)
{
	struct power_supply *psy = dev_get_drvdata(dev);
	struct j36_pmic *p = power_supply_get_drvdata(psy);
	struct j36_pub pub;
	unsigned long flags;
	const char *name = "UNKNOWN";

	spin_lock_irqsave(&p->lock, flags);
	pub = p->pub;
	spin_unlock_irqrestore(&p->lock, flags);

	switch (pub.source) {
	case J36_SOURCE_BATTERY:
		name = "BATTERY";
		break;
	case J36_SOURCE_EXTERNAL:
		name = "EXTERNAL";
		break;
	case J36_SOURCE_DC:
		name = "DC";
		break;
	case J36_SOURCE_USB_DATA:
		name = "USB-DATA";
		break;
	case J36_SOURCE_OTG:
		switch (pub.usb_type) {
		case POWER_SUPPLY_USB_TYPE_SDP:
			name = "USB-SDP";
			break;
		case POWER_SUPPLY_USB_TYPE_CDP:
			name = "USB-CDP";
			break;
		case POWER_SUPPLY_USB_TYPE_DCP:
			name = "USB-DCP";
			break;
		case POWER_SUPPLY_USB_TYPE_APPLE_BRICK_ID:
			name = "USB-APPLE";
			break;
		default:
			name = "USB-UNKNOWN";
			break;
		}
		break;
	default:
		break;
	}

	return sysfs_emit(buf, "%s\n", name);
}
static DEVICE_ATTR_RO(source_kind);

static ssize_t device_language_show(struct device *dev,
                                    struct device_attribute *attr, char *buf);
static ssize_t device_language_store(struct device *dev,
                                     struct device_attribute *attr,
                                     const char *buf, size_t count);
static DEVICE_ATTR_RW(device_language);

/* The MT6592 platform supports bringing CPUs online after PMIC initialization.
 * It has no verified power-down callback, so expose only one-way activation.
 */
static ssize_t activate_cpu_store(struct device *dev,
                                  struct device_attribute *attr,
                                  const char *buf, size_t count)
{
	unsigned int cpu;
	int ret;

	ret = kstrtouint(buf, 10, &cpu);
	if (ret)
		return ret;
	if (cpu >= nr_cpu_ids || !cpu_present(cpu) || !get_cpu_device(cpu))
		return -EINVAL;
	if (cpu_online(cpu))
		return count;
	ret = add_cpu(cpu);
	if (ret < 0)
		return ret;
	return cpu_online(cpu) ? count : -EIO;
}
static DEVICE_ATTR_WO(activate_cpu);

static struct attribute *j36_usb_attrs[] = {
	&dev_attr_activate_cpu.attr,
	&dev_attr_device_language.attr,
	&dev_attr_vbus_sourcing.attr,
	&dev_attr_charger_present.attr,
	&dev_attr_otg_vbus_present.attr,
	&dev_attr_source_kind.attr,
	&dev_attr_power_key_pressed.attr,
	NULL,
};
ATTRIBUTE_GROUPS(j36_usb);

static const struct power_supply_desc j36_usb_desc = {
	.name = "usb",
	.type = POWER_SUPPLY_TYPE_USB,
	/* A bitmask in 6.x, not the old pointer-and-count pair. */
	.usb_types = BIT(POWER_SUPPLY_USB_TYPE_UNKNOWN) |
		     BIT(POWER_SUPPLY_USB_TYPE_SDP) |
		     BIT(POWER_SUPPLY_USB_TYPE_CDP) |
		     BIT(POWER_SUPPLY_USB_TYPE_DCP) |
		     BIT(POWER_SUPPLY_USB_TYPE_APPLE_BRICK_ID),
	.properties = j36_usb_props,
	.num_properties = ARRAY_SIZE(j36_usb_props),
	.get_property = j36_usb_get_property,
};

/* ══════════════════════════════════════════════════════════════════════════
 * POWER OFF (RTC BBPU)
 * ══════════════════════════════════════════════════════════════════════════ */

/*
 * Retire one RTC write.  The RTC is on a 32 kHz domain behind pwrap, so a write
 * is not a write until the bridge retires it.
 *
 * CBUSY is initialised SET and a read failure is a hard return rather than a
 * continue: a zeroed variable plus a swallowed error is a CBUSY that reads clear
 * because nobody looked, and "not read" must never mean "retired".
 */
static int j36_rtc_wait_idle_locked(struct j36_pmic *p, u32 *bbpu)
{
	unsigned int i;

	for (i = 0; i < J36_RTC_CBUSY_TRIES; ++i) {
		if (j36_pwrap_xfer_locked(p, false, J36_RTC_BBPU, 0, bbpu))
			return -EIO;
		if (!(*bbpu & J36_RTC_BBPU_CBUSY))
			return 0;
	}
	return -ETIMEDOUT;
}

static int j36_rtc_trigger_locked(struct j36_pmic *p)
{
	u32 bbpu;
	int ret = j36_pwrap_xfer_locked(p, true, J36_RTC_WRTGR, 1, NULL);

	return ret ?: j36_rtc_wait_idle_locked(p, &bbpu);
}

/* Both halves of the key, each with its own trigger.  A half that does not retire
 * leaves the interface shut, so there is no point continuing to the second word. */
static int j36_rtc_unlock_locked(struct j36_pmic *p)
{
	if (j36_pwrap_xfer_locked(p, true, J36_RTC_PROT, J36_RTC_PROT_KEY1, NULL))
		return -EIO;
	if (j36_rtc_trigger_locked(p))
		return -EIO;
	if (j36_pwrap_xfer_locked(p, true, J36_RTC_PROT, J36_RTC_PROT_KEY2, NULL))
		return -EIO;
	return j36_rtc_trigger_locked(p);
}

/* The preloader may leave the charger in autonomous USB-download mode.
 * Stock charging_hw_init clears SET before pulsing RST. Do this while the
 * RTC holds battery power, independently of which role owns the OTG port. */
static int j36_charger_handoff_locked(struct j36_pmic *p)
{
	u32 con16, value, chrdet = 0;
	int ret;

	if (!charge)
		return 0;
	ret = j36_pwrap_xfer_locked(p, false, J36_CHR_CON16, 0, &con16);
	if (ret)
		return ret;
	value = con16 & ~(J36_CHR_CON16_USBDL_RST | J36_CHR_CON16_USBDL_SET |
			  J36_CHR_CON16_UVLO_VTHL_MASK);
	value |= J36_CHR_CON16_UVLO_VTHL_LOWEST;
	if (!p->charger_handoff && !p->charger_reset_pending && !(con16 & J36_CHR_CON16_USBDL_SET)) {
		ret = j36_pwrap_xfer_locked(p, false, J36_CHR_CON0, 0, &chrdet);
		if (ret)
			return ret;
	}
	if (!p->charger_reset_pending && !(con16 & J36_CHR_CON16_USBDL_SET) &&
	    !(chrdet & J36_CHR_CON0_CHRDET)) {
		/* A battery-only boot with an idle charger needs no reset pulse. */
		return value == (con16 & ~J36_CHR_CON16_USBDL_RST) ? 0 :
			j36_pwrap_xfer_locked(p, true, J36_CHR_CON16, value, NULL);
	}
	p->charger_handoff = false;
	p->charger_reset_pending = true;
	ret = j36_pwrap_xfer_locked(p, true, J36_CHR_CON16, value, NULL);
	if (!ret)
		ret = j36_pwrap_xfer_locked(p, true, J36_CHR_CON16,
					    value | J36_CHR_CON16_USBDL_RST, NULL);
	if (!ret)
		ret = j36_pwrap_xfer_locked(p, false, J36_CHR_CON16, 0, &con16);
	if (ret || (con16 & J36_CHR_CON16_USBDL_SET))
		return ret ?: -EIO;
	p->charger_handoff = true;
	p->charger_reset_pending = false;
	p->charger_active = false;
	p->charger_state_known = false;
	return 0;
}

static int j36_ensure_running_power(struct j36_pmic *p)
{
	unsigned long flags;
	u32 bbpu;
	int ret = 0;

	spin_lock_irqsave(&p->lock, flags);
	if (p->shutting_down)
		goto out;
	ret = j36_rtc_wait_idle_locked(p, &bbpu);
	if (!ret && (bbpu & J36_RTC_RUNNING) != J36_RTC_RUNNING) {
		ret = j36_rtc_unlock_locked(p);
		if (!ret)
			ret = j36_pwrap_xfer_locked(p, true, J36_RTC_BBPU,
						    J36_RTC_BBPU_KEY | J36_RTC_RUNNING, NULL);
		if (!ret)
			ret = j36_rtc_trigger_locked(p);
		if (!ret)
			ret = j36_rtc_wait_idle_locked(p, &bbpu);
		if (!ret && (bbpu & J36_RTC_RUNNING) != J36_RTC_RUNNING)
			ret = -EIO;
	}
	if (!ret)
		ret = j36_charger_handoff_locked(p);
out:
	spin_unlock_irqrestore(&p->lock, flags);
	return ret;
}

/* MT6323 stock get/set_rtc_spare_fg_value use the high byte of AL_HOU.
 * Preserve the alarm hour and all other bits, using the RTC write protocol. */
static int j36_rtc_soc_read(struct j36_pmic *p)
{
	u32 value;
	int ret = j36_pmic_read(p, J36_RTC_AL_HOU, &value);

	if (ret)
		return ret;
	value = (value & J36_RTC_FG_SOC_MASK) >> J36_RTC_FG_SOC_SHIFT;
	return value <= 100 ? (int)value : 0;
}

static int j36_rtc_soc_save(struct j36_pmic *p, int pct)
{
	unsigned long flags;
	u32 value, verify;
	int ret;

	spin_lock_irqsave(&p->lock, flags);
	if (p->shutting_down) {
		spin_unlock_irqrestore(&p->lock, flags);
		return -ESHUTDOWN;
	}
	ret = j36_pwrap_xfer_locked(p, false, J36_RTC_AL_HOU, 0, &value);
	if (!ret)
		ret = j36_rtc_unlock_locked(p);
	if (!ret) {
		value = (value & ~J36_RTC_FG_SOC_MASK) |
			((u32)pct << J36_RTC_FG_SOC_SHIFT);
		ret = j36_pwrap_xfer_locked(p, true, J36_RTC_AL_HOU, value, NULL);
	}
	if (!ret)
		ret = j36_rtc_trigger_locked(p);
	if (!ret)
		ret = j36_pwrap_xfer_locked(p, false, J36_RTC_AL_HOU, 0, &verify);
	if (!ret && (verify & J36_RTC_FG_SOC_MASK) !=
	    (value & J36_RTC_FG_SOC_MASK))
		ret = -EIO;
	spin_unlock_irqrestore(&p->lock, flags);
	if (ret)
		dev_warn_ratelimited(p->dev, "RTC fuel gauge save failed: %d\n", ret);
	return ret;
}

/* MediaTek RTC_NEW_SPARE1 is the battery-backed upper byte of AL_DOM.
 * The stock RTC map reserves this byte. Use A1..A9 for Diamond locale IDs,
 * keeping the alarm day and the separate fuel-gauge byte intact.
 * See Android MediaTek mtk_rtc_common.c (android-4.4.4_r3). */
static ssize_t device_language_show(struct device *dev,
                                    struct device_attribute *attr, char *buf)
{
    struct j36_pmic *p = power_supply_get_drvdata(dev_get_drvdata(dev));
    u32 value;
    int ret = j36_pmic_read(p, J36_RTC_AL_DOM, &value);

    if (ret)
        return ret;
    value = (value & J36_RTC_LOCALE_MASK) >> 8;
    return sysfs_emit(buf, "%d\n", value >= J36_RTC_LOCALE_TAG + 1 &&
                      value <= J36_RTC_LOCALE_TAG + 9 ?
                      (int)value - J36_RTC_LOCALE_TAG - 1 : -1);
}

static ssize_t device_language_store(struct device *dev,
                                     struct device_attribute *attr,
                                     const char *buf, size_t count)
{
    struct j36_pmic *p = power_supply_get_drvdata(dev_get_drvdata(dev));
    unsigned long flags;
    unsigned int language;
    u32 value, verify, encoded;
    int ret = kstrtouint(buf, 10, &language);

    if (ret)
        return ret;
    if (language >= 9)
        return -EINVAL;
    encoded = (J36_RTC_LOCALE_TAG + language + 1) << 8;
    spin_lock_irqsave(&p->lock, flags);
    ret = j36_pwrap_xfer_locked(p, false, J36_RTC_AL_DOM, 0, &value);
    if (!ret && (value & J36_RTC_LOCALE_MASK) != encoded) {
        ret = j36_rtc_unlock_locked(p);
        if (!ret)
            ret = j36_pwrap_xfer_locked(p, true, J36_RTC_AL_DOM,
                         (value & ~J36_RTC_LOCALE_MASK) | encoded, NULL);
        if (!ret)
            ret = j36_rtc_trigger_locked(p);
        if (!ret)
            ret = j36_pwrap_xfer_locked(p, false, J36_RTC_AL_DOM, 0, &verify);
        if (!ret && (verify & J36_RTC_LOCALE_MASK) != encoded)
            ret = -EIO;
    }
    spin_unlock_irqrestore(&p->lock, flags);
    if (ret)
        return ret;
    return count;
}

/* MT6323 calendar, using the same serialized PWRAP transport as the gauge. */
#define J36_RTC_TC_SEC 0x800a

static int j36_rtc_read_time(struct device *dev, struct rtc_time *tm)
{
    struct j36_pmic *p = dev_get_drvdata(dev);
    static const u16 masks[] = { 0x3f, 0x3f, 0x1f, 0x1f, 0x07, 0x0f, 0x7f };
    unsigned long flags;
    u32 words[ARRAY_SIZE(masks)], seconds;
    unsigned int attempt, i;
    int ret = -EIO;

    spin_lock_irqsave(&p->lock, flags);
    for (attempt = 0; attempt < 3; ++attempt) {
        for (i = 0; i < ARRAY_SIZE(words); ++i) {
            ret = j36_pwrap_xfer_locked(p, false, J36_RTC_TC_SEC + 2*i, 0, &words[i]);
            if (ret)
                goto out;
            words[i] &= masks[i];
        }
        ret = j36_pwrap_xfer_locked(p, false, J36_RTC_TC_SEC, 0, &seconds);
        if (ret)
            goto out;
        if ((seconds & masks[0]) == words[0]) {
            tm->tm_sec = words[0];
            tm->tm_min = words[1];
            tm->tm_hour = words[2];
            tm->tm_mday = words[3];
            tm->tm_wday = words[4];
            tm->tm_mon = words[5] - 1;
            tm->tm_year = words[6] + 68;
            ret = rtc_valid_tm(tm);
            goto out;
        }
        ret = -EAGAIN;
    }
out:
    spin_unlock_irqrestore(&p->lock, flags);
    return ret;
}

static int j36_rtc_set_time(struct device *dev, struct rtc_time *tm)
{
    struct j36_pmic *p = dev_get_drvdata(dev);
    unsigned long flags;
    unsigned int i;
    int ret;
    struct rtc_time normalized;
    u32 words[7];

    ret = rtc_valid_tm(tm);
    if (ret)
        return ret;
    if (tm->tm_year < 68 || tm->tm_year > 195)
        return -ERANGE;
    rtc_time64_to_tm(rtc_tm_to_time64(tm), &normalized);
    words[0] = normalized.tm_sec;
    words[1] = normalized.tm_min;
    words[2] = normalized.tm_hour;
    words[3] = normalized.tm_mday;
    words[4] = normalized.tm_wday;
    words[5] = normalized.tm_mon + 1;
    words[6] = normalized.tm_year - 68;

    spin_lock_irqsave(&p->lock, flags);
    ret = j36_rtc_unlock_locked(p);
    for (i = 0; !ret && i < ARRAY_SIZE(words); ++i)
        ret = j36_pwrap_xfer_locked(p, true, J36_RTC_TC_SEC + 2*i, words[i], NULL);
    if (!ret)
        ret = j36_rtc_trigger_locked(p);
    spin_unlock_irqrestore(&p->lock, flags);
    return ret;
}

static const struct rtc_class_ops j36_rtc_ops = {
    .read_time = j36_rtc_read_time,
    .set_time = j36_rtc_set_time,
};

static void j36_register_rtc(struct j36_pmic *p)
{
    struct rtc_device *rtc = devm_rtc_allocate_device(p->dev);
    int ret;

    if (IS_ERR(rtc)) {
        dev_warn(p->dev, "RTC allocation failed: %ld\n", PTR_ERR(rtc));
        return;
    }
    rtc->ops = &j36_rtc_ops;
    rtc->range_min = mktime64(1970, 1, 1, 0, 0, 0);
    clear_bit(RTC_FEATURE_ALARM, rtc->features);
    rtc->range_max = mktime64(2095, 12, 31, 23, 59, 59);
    ret = devm_rtc_register_device(rtc);
    if (ret)
        dev_warn(p->dev, "RTC registration failed: %d\n", ret);
}

static void j36_gpio_prepare_output_low(struct j36_pmic *p, unsigned int pin)
{
	u32 bank = pin / J36_GPIO_PINS_PER_BANK * J36_GPIO_BANK_STRIDE;
	u32 bit = BIT(pin % J36_GPIO_PINS_PER_BANK);

	writel(bit, p->gpio + J36_GPIO_DOUT + bank + 8);
	writel(bit, p->gpio + J36_GPIO_DIR + bank + 4);
}

/* Original hal_rtc_bbpu_pwdn leaves external 32 kHz consumers running.
 * GPIO37 changes mux after BBPU on the crystal-less, battery-only board. */
static int j36_rtc_prepare_cut_locked(struct j36_pmic *p)
{
	static const unsigned int pads[] = { 90, 110, 112 };
	u32 value;
	unsigned int i;
	int ret;

	p->park_gpio37 = false;
	ret = j36_rtc_unlock_locked(p);
	if (ret)
		return ret;
	ret = j36_pwrap_xfer_locked(p, false, J36_RTC_PDN1, 0, &value);
	if (ret)
		return ret;
	if (!(value & J36_RTC_PDN1_32K_USERS)) {
		ret = j36_pwrap_xfer_locked(p, false, J36_RTC_CON, 0, &value);
		if (!ret)
			ret = j36_pwrap_xfer_locked(p, true, J36_RTC_CON,
						    value | J36_RTC_CON_F32KOB, NULL);
		if (!ret)
			ret = j36_rtc_trigger_locked(p);
		if (ret)
			return ret;
	}
	if (!p->gpio)
		return 0;
	if (p->vbus_pin >= 0) {
		j36_gpio_prepare_output_low(p, p->vbus_pin);
		j36_gpio_select_gpio(p, p->vbus_pin);
	}
	for (i = 0; i < ARRAY_SIZE(pads); i++) {
		j36_gpio_prepare_output_low(p, pads[i]);
		j36_gpio_select_gpio(p, pads[i]);
	}
	ret = j36_pwrap_xfer_locked(p, false, J36_RTC_SPAR0, 0, &value);
	if (ret || (value & J36_RTC_SPAR0_XTAL))
		return ret;
	ret = j36_pwrap_xfer_locked(p, false, J36_CHR_CON0, 0, &value);
	if (!ret && !(value & J36_CHR_CON0_CHRDET)) {
		j36_gpio_prepare_output_low(p, 37);
		p->park_gpio37 = true;
	}
	return ret;
}

#define J36_POWER_OFF_TIMEOUT_MS	10000
#define J36_POWER_KEY_POLL_MS		20

/* Once WRTGR has been posted, even a failed readback can mean the rail is
 * already falling. Neither the deadline worker nor sys-off may send it again. */
static int j36_rtc_request_cut(struct j36_pmic *p)
{
	unsigned long flags;
	u32 value;
	int ret;

	spin_lock_irqsave(&p->lock, flags);
	if (p->power_cut == CUT_IDLE) {
		ret = j36_pwrap_xfer_locked(p, false, J36_CHRSTATUS, 0, &value);
		if (ret || !(value & J36_CHRSTATUS_PWRKEY_RELEASED)) {
			ret = ret ?: -EBUSY;
			goto out;
		}
		ret = j36_rtc_prepare_cut_locked(p);
		if (ret)
			goto out;
	}
	if (p->power_cut != CUT_SENT) {
		ret = j36_pwrap_xfer_locked(p, false, J36_CHRSTATUS, 0, &value);
		if (ret || !(value & J36_CHRSTATUS_PWRKEY_RELEASED)) {
			ret = ret ?: -EBUSY;
			goto out;
		}
		if (p->power_cut == CUT_IDLE) {
			ret = j36_pwrap_xfer_locked(p, true, J36_RTC_BBPU,
					J36_RTC_BBPU_KEY | J36_RTC_BBPU_PWREN | J36_RTC_BBPU_AUTO, NULL);
			if (ret)
				goto out;
			p->power_cut = CUT_STAGED;
		}
		ret = j36_pwrap_xfer_locked(p, true, J36_RTC_WRTGR, 1, NULL);
		if (ret)
			goto out;
		p->power_cut = CUT_SENT;
	}
	ret = j36_rtc_wait_idle_locked(p, &value);
	if (!ret && p->park_gpio37) {
		j36_gpio_select_gpio(p, 37);
		p->park_gpio37 = false;
	}
out:
	spin_unlock_irqrestore(&p->lock, flags);
	return ret;
}

static int j36_pmic_power_off_prepare(struct sys_off_data *data)
{
	struct j36_pmic *p = data->cb_data;
	u32 status;

	cancel_delayed_work_sync(&p->poll_work);
	cancel_delayed_work_sync(&p->power_off_work);
	while (p->power_cut != CUT_SENT &&
	       !j36_pmic_read(p, J36_CHRSTATUS, &status) &&
	       !(status & J36_CHRSTATUS_PWRKEY_RELEASED))
		msleep(J36_POWER_KEY_POLL_MS);
	return NOTIFY_DONE;
}

static void j36_pmic_power_off_poll(struct j36_pmic *p)
{
	u32 value;
	int ret;

	if (p->power_cut != CUT_SENT || p->park_gpio37) {
		ret = j36_rtc_request_cut(p);
		if (p->power_cut != CUT_SENT) {
			/* Only consecutive bus failures before the command was posted
			 * can force recovery. Holding the shutdown key is expected. */
			if (ret == -EBUSY)
				p->cut_errors = 0;
			else if (++p->cut_errors >= 8) {
				dev_emerg(p->dev, "RTC unreachable during power off (%d)\n", ret);
				emergency_restart();
			}
			return;
		}
	}
	/* The original key was up when the cut was issued. A down sample now
	 * is a new boot request, including in the first rail-settling interval. */
	if (!j36_pmic_read(p, J36_CHRSTATUS, &value) &&
	    !(value & J36_CHRSTATUS_PWRKEY_RELEASED))
		machine_restart("j36-power-key");
	if (chgreboot && !j36_drvvbus_asserted(p) &&
	    !j36_pmic_read(p, J36_CHR_CON0, &value) && (value & J36_CHR_CON0_CHRDET)) {
		if (++p->cut_polls >= 5)
			machine_restart("j36-charge-park");
	} else {
		p->cut_polls = 0;
	}
}

static int j36_pmic_power_off(struct sys_off_data *data)
{
	for (;;) {
		j36_pmic_power_off_poll(data->cb_data);
		mdelay(J36_POWER_KEY_POLL_MS);
	}
	return NOTIFY_DONE;
}

static void j36_pmic_power_off_fallback(struct work_struct *work)
{
	struct j36_pmic *p = container_of(to_delayed_work(work), struct j36_pmic,
					 power_off_work);

	if (!p->deadline_reported) {
		p->deadline_reported = true;
		dev_emerg(p->dev, "device shutdown timed out, requesting RTC power off\n");
		kmsg_dump(KMSG_DUMP_SHUTDOWN);
	}
	j36_pmic_power_off_poll(p);
	queue_delayed_work(system_highpri_wq, &p->power_off_work,
			   msecs_to_jiffies(J36_POWER_KEY_POLL_MS));
}

static int j36_pmic_reboot_notify(struct notifier_block *nb,
				  unsigned long action, void *data)
{
	struct j36_pmic *p = container_of(nb, struct j36_pmic, reboot_notifier);
	unsigned long flags;

	if (action == SYS_POWER_OFF) {
		spin_lock_irqsave(&p->lock, flags);
		WRITE_ONCE(p->shutting_down, true);
		spin_unlock_irqrestore(&p->lock, flags);
		queue_delayed_work(system_highpri_wq, &p->power_off_work,
				   msecs_to_jiffies(J36_POWER_OFF_TIMEOUT_MS));
	}
	return NOTIFY_DONE;
}

static void j36_pmic_cancel_power_off(void *data)
{
	struct j36_pmic *p = data;

	cancel_delayed_work_sync(&p->power_off_work);
}

/* ══════════════════════════════════════════════════════════════════════════
 * PROBE
 * ══════════════════════════════════════════════════════════════════════════ */

/*
 * Map a window named by a phandle.  The region is deliberately NOT claimed: these
 * are shared SoC blocks -- the GPIO controller belongs to the input adapter as
 * much as to this driver, the PERI gate and the USB PHY window belong to
 * j36_mt6592_usb_phy -- and a request_mem_region here would make load order
 * decide which driver probes.  The same helper, and the same reasoning, as
 * j36_mt6592_input.
 */
static void __iomem *j36_iomap_phandle(struct device *dev, const char *property)
{
	struct device_node *node;
	struct resource resource;
	void __iomem *base;
	int ret;

	node = of_parse_phandle(dev->of_node, property, 0);
	if (!node)
		return ERR_PTR(-EINVAL);
	ret = of_address_to_resource(node, 0, &resource);
	of_node_put(node);
	if (ret)
		return ERR_PTR(ret);

	base = devm_ioremap(dev, resource.start, resource_size(&resource));
	if (!base)
		return ERR_PTR(-ENOMEM);
	return base;
}

static void j36_pmic_cancel_poll(void *data)
{
	struct j36_pmic *p = data;

	cancel_delayed_work_sync(&p->poll_work);
}

/* Withdraw the door before the devm ioremaps behind it go away.  A WiFi bring-up
 * in flight at this moment gets -ENODEV from its next rail write and fails the
 * way it would have if this module had never loaded. */
static void j36_pmic_unpublish(void *data)
{
	mutex_lock(&j36_source_lock);
	if (READ_ONCE(j36_pmic_singleton) == data)
		WRITE_ONCE(j36_pmic_singleton, NULL);
	mutex_unlock(&j36_source_lock);
}

static int j36_pmic_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct power_supply_config cfg = { };
	struct power_supply_config usb_cfg = { };
	struct j36_pmic *p;
	void __iomem *base;
	bool running_power;
	u32 value;
	int ret;

	p = devm_kzalloc(dev, sizeof(*p), GFP_KERNEL);
	if (!p)
		return -ENOMEM;

	p->dev = dev;
	platform_set_drvdata(pdev, p);
	p->vbus_pin = -1;
	p->online = -1;
	p->hw_ocv_mv = -1;
	p->soc_dep = -1;
	p->rtc_soc = -1;
	p->soc_car_base = -1;
	p->bc11_type = POWER_SUPPLY_USB_TYPE_UNKNOWN;
	spin_lock_init(&p->lock);
	j36_ring_forget(&p->batsns);
	j36_ring_forget(&p->vchr);
	j36_ring_forget(&p->delta);
	p->pub.status = POWER_SUPPLY_STATUS_UNKNOWN;
	p->pub.usb_type = POWER_SUPPLY_USB_TYPE_UNKNOWN;
	p->pub.capacity = -1;
	p->pub.voltage_uv = -1;
	p->pub.ocv_uv = -1;
	p->pub.charger_uv = -1;
	p->pub.cv_uv = -1;
	p->pub.input_limit_ua = -1;
	p->pub.charge_step_ua = -1;
	p->charge_step_ma = -1;
	p->input_step_code = J36_CHR_CON4_CS_VTH_DEFAULT;
	p->pub.online = -1;

	/* The only mandatory one.  Everything this driver does goes through it. */
	base = j36_iomap_phandle(dev, "j36,pwrap-controller");
	if (IS_ERR(base))
		return dev_err_probe(dev, PTR_ERR(base), "map PWRAP\n");
	p->pwrap = base;

	/*
	 * The optional three, and what each one costs to be without.
	 *
	 * pericfg + usb-phy are a PAIR: BC1.2 needs the mux bit, the mux bit is
	 * behind the clock gate, and touching a gated MediaTek peripheral stalls
	 * the bus until the watchdog resets the board.  Either one missing means
	 * neither is used and the charger runs at the conservative default.
	 *
	 * gpio + drvvbus-pad are how the OTG port's 5 V is read.  Without them
	 * usb/vbus_sourcing answers -1 and chrin_shared has nothing to act on --
	 * which on this board costs a dashboard row and nothing else, because
	 * CHRDET is the DC inlet and decides charging on its own.
	 */
	base = j36_iomap_phandle(dev, "j36,pericfg-controller");
	if (!IS_ERR(base))
		p->pericfg = base;
	base = j36_iomap_phandle(dev, "j36,usb-phy-controller");
	if (!IS_ERR(base))
		p->usbphy = base;
	if (!p->pericfg || !p->usbphy) {
		p->pericfg = NULL;
		p->usbphy = NULL;
		dev_info(dev,
			 "no pericfg/usb-phy pair: BC1.2 is off and the charger will use the %u mA default\n",
			 j36_cs_vth_ma[J36_CHR_CON4_CS_VTH_DEFAULT]);
	}

	base = j36_iomap_phandle(dev, "j36,gpio-controller");
	if (!IS_ERR(base))
		p->gpio = base;
	j36_charge_led_init(p);
	if (p->gpio && !of_property_read_u32(dev->of_node, "j36,drvvbus-pad", &value)) {
		if (value > J36_GPIO_PIN_MAX)
			dev_warn(dev, "j36,drvvbus-pad %u is out of range; usb/vbus_sourcing will answer -1\n",
				 value);
		else
			p->vbus_pin = value;
	}
	if (p->vbus_pin < 0)
		dev_info(dev,
			 "no DRVVBUS pad: usb/vbus_sourcing answers -1 and chrin_shared can do nothing\n");

	p->poll_ms = J36_POLL_MS_DEFAULT;
	if (!of_property_read_u32(dev->of_node, "poll-interval-ms", &value))
		p->poll_ms = value;
	if (poll_ms)
		p->poll_ms = poll_ms;
	p->poll_ms = clamp(p->poll_ms, (unsigned int)J36_POLL_MS_MIN,
			   (unsigned int)J36_POLL_MS_MAX);

	cfg.drv_data = p;
	p->battery = devm_power_supply_register(dev, &j36_battery_desc, &cfg);
	if (IS_ERR(p->battery))
		return dev_err_probe(dev, PTR_ERR(p->battery),
				     "register the battery supply\n");

	/*
	 * A SECOND CONFIG, and the reason is that attr_grp is not a driver-wide
	 * setting.  power_supply_register copies it straight into dev->groups, so
	 * whichever supplies are handed this struct get the attribute -- and
	 * vbus_sourcing under battery/ would be a lie about a pad that has nothing
	 * to do with the cell.  The battery keeps the plain cfg above.
	 */
	usb_cfg.drv_data = p;
	usb_cfg.attr_grp = j36_usb_groups;
	p->usb = devm_power_supply_register(dev, &j36_usb_desc, &usb_cfg);
	if (IS_ERR(p->usb))
		return dev_err_probe(dev, PTR_ERR(p->usb),
				     "register the USB supply\n");

	INIT_DELAYED_WORK(&p->poll_work, j36_pmic_poll);
	ret = devm_add_action_or_reset(dev, j36_pmic_cancel_poll, p);
	if (ret)
		return ret;

	if (poweroff) {
		INIT_DELAYED_WORK(&p->power_off_work, j36_pmic_power_off_fallback);
		ret = devm_register_sys_off_handler(dev, SYS_OFF_MODE_POWER_OFF_PREPARE,
						    SYS_OFF_PRIO_DEFAULT,
						    j36_pmic_power_off_prepare, p);
		if (ret)
			return dev_err_probe(dev, ret,
					     "register the power-off prepare handler\n");
		ret = devm_register_sys_off_handler(dev, SYS_OFF_MODE_POWER_OFF,
						    SYS_OFF_PRIO_DEFAULT,
						    j36_pmic_power_off, p);
		if (ret)
			return dev_err_probe(dev, ret,
					     "register the power-off handler\n");
		ret = devm_add_action_or_reset(dev, j36_pmic_cancel_power_off, p);
		if (ret)
			return ret;
		p->reboot_notifier.notifier_call = j36_pmic_reboot_notify;
		p->reboot_notifier.priority = INT_MAX;
		ret = devm_register_reboot_notifier(dev, &p->reboot_notifier);
		if (ret)
			return dev_err_probe(dev, ret, "register the power-off deadline\n");
	}

	/* Open the door only now: everything a caller could reach through it --
	 * the pwrap mapping and the lock that serialises it -- is up. */
	WRITE_ONCE(j36_pmic_singleton, p);
	ret = devm_add_action_or_reset(dev, j36_pmic_unpublish, p);
	if (ret)
		return ret;

	/* The charger source is named because it is the thing that was wrong for
	 * an entire release: "DC inlet" is a board with two connectors, where
	 * CHRDET decides charging by itself, and it is what a J36 Ultra is. */
	dev_info(dev, "MT6592 PMIC: %ums poll, charger %s, BC1.2 %s, charging off the %s%s\n",
		 p->poll_ms, charge ? "on" : "OFF (read-only gauge)",
		 (bc11 && p->usbphy) ? "on" : "off",
		 chrin_shared ? "one shared connector (chrin_shared=1)" : "DC inlet",
		 p->vbus_pin >= 0 ? ", DRVVBUS readable" : "");

	running_power = j36_pwrap_up(p) && !j36_ensure_running_power(p);
	if (!running_power)
		dev_warn(dev, "battery power handoff will be retried by the power worker\n");
	/* The dedicated DC inlet remains available while OTG sources VBUS. */
	if (running_power && ((dc_only && !chrin_shared) || !j36_drvvbus_asserted(p))) {
		int online = j36_charger_online(p, NULL);

		j36_hw_ocv_prime(p);
		if (online >= 0)
			j36_charge_led(p, online ? 0 : 1);
		/* Preserve the battery-only handoff. The poll owns offline transitions. */
		if (online == 1)
			j36_charger_arm(p, true);
	}

	/* PID 1 loads this module before MUSB for the one-shot classifier.
	 * Finish and release D+/D- before init_module returns. Do not classify
	 * an unknown or self-sourced input, and discard a removed cable. */
	if (running_power && bc11_boot && p->usbphy && p->pericfg && p->gpio && p->vbus_pin >= 0 &&
	    j36_pwrap_up(p) && !j36_drvvbus_asserted(p) &&
	    j36_charger_online(p, NULL) == 1) {
		int raw, attempt;

		/* The ADC may still be settling after the preloader. Give it a
		 * bounded retry window while the USB PHY is still unclaimed. */
		for (attempt = 0; attempt < 8; ++attempt) {
			if (j36_charger_online(p, NULL) != 1 ||
			    j36_drvvbus_asserted(p))
				break;
			if (!j36_adc_convert(p, J36_ADC_VCHR_CHANNEL, J36_ADC_VCHR_DATA, &raw) &&
			    j36_vchr_mv(raw) >= 4600) {
				j36_bc11_run(p);
				if (j36_charger_online(p, NULL) != 1) {
					j36_bc11_forget(p);
					break;
				}
				if (p->bc11_done)
					break;
				/* Keep charging watchdog alive during a failed probe. */
				j36_charger_arm(p, true);
			}
			msleep(100);
		}
	}

	/* Not scheduled at zero: the LK has just been through its own charging
	 * path and pwrap wants a moment, and nothing is waiting on the first
	 * reading closely enough for a hundred milliseconds to matter. */
	schedule_delayed_work(&p->poll_work, msecs_to_jiffies(100));
	j36_register_rtc(p);
	return 0;
}

static const struct of_device_id j36_pmic_of_match[] = {
	{ .compatible = "j36,j36-ultra-pmic" },
	{ }
};
MODULE_DEVICE_TABLE(of, j36_pmic_of_match);

static struct platform_driver j36_pmic_driver = {
	.probe = j36_pmic_probe,
	.driver = {
		.name = "j36-mt6592-pmic",
		.of_match_table = j36_pmic_of_match,
	},
};
module_platform_driver(j36_pmic_driver);

MODULE_DESCRIPTION("J36 Ultra MT6592 PMIC battery, charger and power-off");
MODULE_AUTHOR("Diamond / PowerEngine integration");
MODULE_LICENSE("GPL");
