// SPDX-License-Identifier: GPL-3.0-only
#include <signal.h>

#if defined(__arm__) && defined(__GLIBC__) && defined(__ARM_PCS_VFP)
#include <stddef.h>
#include <stdint.h>

/* On ARM Bionic allocates 64 words for the entire jmp_buf. Even without a
 * saved signal mask, glibc writes its mask flag *after* those 64 words.
 * Save the AAPCS nonvolatile registers at the guest call boundary, before
 * any C prologue. Only word alignment is guaranteed by the guest. */
struct arm_jump {
	uint32_t core[8];   /* r4-r11 */
	uint32_t sp, lr;
	uint32_t vfp[16];   /* d8-d15 */
	int save_mask;
	sigset_t mask;
	uintptr_t guard;
};
_Static_assert(offsetof(struct arm_jump, save_mask) == 104, "ARM register layout");
_Static_assert(sizeof(struct arm_jump) <= 64 * 4, "Bionic ARM jmp_buf");
_Static_assert(_Alignof(struct arm_jump) == 4, "Bionic ARM jmp_buf alignment");

extern uintptr_t __stack_chk_guard;
extern void __stack_chk_fail(void) __attribute__((noreturn));

__attribute__((visibility("hidden")))
int arm_save_mask(struct arm_jump *env, int save)
{
	env->save_mask = save && sigprocmask(SIG_SETMASK, NULL, &env->mask) == 0;
	env->guard = __stack_chk_guard ^ env->sp ^ env->lr;
	return 0;
}

/* Tail-call the helper so that both returns go to the guest's original
 * link register, including when the caller runs Thumb code. */
__asm__(
	".pushsection .text\n"
	".syntax unified\n"
	".arm\n"
	".p2align 2\n"
	".global bionic_setjmp, bionic__setjmp, bionic_sigsetjmp, bionic___sigsetjmp\n"
	".type bionic_setjmp,%function\n"
	".type bionic__setjmp,%function\n"
	".type bionic_sigsetjmp,%function\n"
	".type bionic___sigsetjmp,%function\n"
	"bionic_setjmp:\n"
	"mov r1, #1\n"
	"b 1f\n"
	"bionic__setjmp:\n"
	"mov r1, #0\n"
	"bionic_sigsetjmp:\n"
	"bionic___sigsetjmp:\n"
	"1: mov r2, r0\n"
	"stmia r2!, {r4-r11}\n"
	"mov ip, sp\n"
	"stmia r2!, {ip, lr}\n"
	"vstmia r2, {d8-d15}\n"
	"b arm_save_mask\n"
	".hidden arm_resume\n"
	".global arm_resume\n"
	".type arm_resume,%function\n"
	"arm_resume:\n"
	"ldmia r0!, {r4-r11}\n"
	"ldmia r0!, {ip, lr}\n"
	"vldmia r0, {d8-d15}\n"
	"mov sp, ip\n"
	"mov r0, r1\n"
	"bx lr\n"
	".popsection\n");

__attribute__((visibility("hidden"), noreturn))
extern void arm_resume(struct arm_jump *, int);

__attribute__((noreturn))
void bionic_siglongjmp(struct arm_jump *env, int result)
{
	if (env->guard != (__stack_chk_guard ^ env->sp ^ env->lr))
		__stack_chk_fail();
	if (env->save_mask)
		sigprocmask(SIG_SETMASK, &env->mask, NULL);
	arm_resume(env, result ? result : 1);
}

extern __typeof__(bionic_siglongjmp) bionic_longjmp __attribute__((alias("bionic_siglongjmp"), noreturn));
extern __typeof__(bionic_siglongjmp) bionic__longjmp __attribute__((alias("bionic_siglongjmp"), noreturn));
#endif
