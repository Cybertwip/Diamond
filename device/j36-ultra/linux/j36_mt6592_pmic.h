/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Shared MT6323 register access for PMIC clients.
 *
 * WACS2 -- the MT6592's bridge to the MT6323 companion die -- is one state
 * machine with one result register, and a transaction on it is three writes and a
 * poll with no hardware arbitration between them.  A second driver holding a
 * second lock over a second ioremap of the same window is not a second lock, it is
 * none: one transaction collects the other's result, clears the valid flag under
 * it, and both come away with a number that looks fine.  So there is exactly one
 * owner of that FSM in this kernel, and everyone else comes through here.
 *
 * Wi-Fi uses these calls for its connectivity rails, and audio for codec
 * registers. Module dependencies enforce the PMIC driver's load order.
 */
#ifndef J36_MT6592_PMIC_H
#define J36_MT6592_PMIC_H

#include <linux/types.h>

/*
 * All return -ENODEV until j36_mt6592_pmic has finished probing, and a negative
 * transport error if the bridge does not answer.  j36_pmic_pwrap_update() returns
 * 1 when the register changed and 0 when it already held that value; callers that
 * only care whether it worked can test for < 0.
 *
 * All take the PMIC's spinlock and are safe from any context that can spin.
 */
int j36_pmic_pwrap_update(u32 adr, u32 clr, u32 set);
int j36_pmic_pwrap_read(u32 adr, u32 *rdata);
/* Full-register writes preserve write-only SET/CLR alias semantics. */
int j36_pmic_pwrap_write(u32 adr, u32 value);

/* Sleepable; only MUSB may grant a pre-pull-up probe window.
 * vbus: -1 unavailable, 0 absent, 1 externally powered. */
int j36_pmic_usb_source(int vbus, bool probe, bool data_session);
int j36_pmic_usb_charger_present(void);

#endif /* J36_MT6592_PMIC_H */
