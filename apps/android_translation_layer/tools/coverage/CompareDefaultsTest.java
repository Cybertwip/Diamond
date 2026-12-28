// SPDX-License-Identifier: GPL-3.0-only
import org.objectweb.asm.Opcodes;
import org.objectweb.asm.tree.*;

/** Standalone host checks. The fixtures are read by ASM and never loaded as bytecode. */
public final class CompareDefaultsTest implements Opcodes {
	private static MethodNode answer(int value) {
		MethodNode m = new MethodNode(ACC_PUBLIC, "answer", "()I", null, null);
		m.instructions.add(new IntInsnNode(BIPUSH, value));
		m.instructions.add(new InsnNode(IRETURN));
		return m;
	}

	private static MethodNode argument(int slot) {
		MethodNode m = new MethodNode(ACC_PUBLIC, "choice", "(II)I", null, null);
		m.instructions.add(new VarInsnNode(ILOAD, slot));
		m.instructions.add(new InsnNode(IRETURN));
		return m;
	}

	private static MethodNode unsupported(String reason) {
		MethodNode m = new MethodNode(ACC_PUBLIC, "unsupported", "()V", null, null);
		String type = "java/lang/UnsupportedOperationException";
		m.instructions.add(new TypeInsnNode(NEW, type));
		m.instructions.add(new InsnNode(DUP));
		m.instructions.add(new LdcInsnNode(reason));
		m.instructions.add(new MethodInsnNode(INVOKESPECIAL, type, "<init>", "(Ljava/lang/String;)V", false));
		m.instructions.add(new InsnNode(ATHROW));
		return m;
	}

	private static void check(MethodNode a, MethodNode b, boolean expected) {
		if (CompareDefaults.matches(a, b) != expected)
			throw new AssertionError(a.name + a.desc);
	}

	public static void main(String[] args) throws Exception {
		check(answer(64), answer(64), true);
		check(answer(63), answer(64), false);
		check(argument(1), argument(2), false);
		check(argument(2), argument(2), true);
		check(unsupported("API unavailable"), unsupported("API unavailable"), true);
		check(unsupported("API unavailable"), unsupported("other"), false);
		MethodNode m = answer(63);
		m.access |= ACC_STATIC;
		check(answer(63), m, false);
		m.access = ACC_PROTECTED;
		check(answer(63), m, false);
		m = answer(63);
		m.desc = "(I)I";
		check(answer(63), m, false);
		m = answer(63);
		m.tryCatchBlocks.add(new TryCatchBlockNode(new LabelNode(), new LabelNode(), new LabelNode(), null));
		check(answer(63), m, false);
		m = answer(63);
		m.instructions.insert(new LabelNode());
		check(answer(63), m, true);
		// Identical names of fields do not imply identical values.
		m.instructions.set(m.instructions.get(1), new FieldInsnNode(GETSTATIC, "Test", "ANSWER", "I"));
		check(m, m, false);
		System.out.println("Comparison checks passed");
	}
}
