// SPDX-License-Identifier: GPL-3.0-only
import java.io.PrintWriter;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.Map;
import java.util.Objects;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;
import org.objectweb.asm.ClassReader;
import org.objectweb.asm.Opcodes;
import org.objectweb.asm.tree.*;

/**
 * Compare uninstrumented ATL classes with a framework implementation, never
 * android.jar (the SDK compile-time stubs). Neither archive is class-loaded.
 * Keep every candidate and its original detector label in the report.
 */
public final class CompareDefaults {
	private static final int FLAGS = Opcodes.ACC_STATIC | Opcodes.ACC_PUBLIC | Opcodes.ACC_PROTECTED
	    | Opcodes.ACC_PRIVATE | Opcodes.ACC_SYNCHRONIZED | Opcodes.ACC_FINAL;

	private static boolean sameInstruction(AbstractInsnNode a, AbstractInsnNode b) {
		if (a.getOpcode() != b.getOpcode() || a.getType() != b.getType())
			return false;
		switch (a.getType()) {
		case AbstractInsnNode.INSN:
			return true;
		case AbstractInsnNode.VAR_INSN:
			return ((VarInsnNode)a).var == ((VarInsnNode)b).var;
		case AbstractInsnNode.INT_INSN:
			return ((IntInsnNode)a).operand == ((IntInsnNode)b).operand;
		case AbstractInsnNode.LDC_INSN:
			Object value = ((LdcInsnNode)a).cst;
			return (value instanceof String || value instanceof Number)
			    && Objects.equals(value, ((LdcInsnNode)b).cst);
		case AbstractInsnNode.TYPE_INSN:
			TypeInsnNode allocation = (TypeInsnNode)a;
			return allocation.desc.equals(((TypeInsnNode)b).desc)
			    && (a.getOpcode() == Opcodes.ANEWARRAY || allocation.desc.equals("java/lang/UnsupportedOperationException"));
		case AbstractInsnNode.METHOD_INSN:
			MethodInsnNode first = (MethodInsnNode)a, second = (MethodInsnNode)b;
			return first.owner.equals(second.owner) && first.name.equals(second.name)
			    && first.desc.equals(second.desc) && first.itf == second.itf
			    && ((first.owner.equals("java/util/Collections") && first.name.startsWith("empty"))
			        || (first.owner.equals("java/lang/UnsupportedOperationException") && first.name.equals("<init>")));
		default:
			// Identical field and call names do not establish identical results.
			return false;
		}
	}

	static boolean matches(MethodNode method, MethodNode reference) {
		if (!method.name.equals(reference.name) || !method.desc.equals(reference.desc)
		    || ((method.access ^ reference.access) & FLAGS) != 0
		    || !method.tryCatchBlocks.isEmpty() || !reference.tryCatchBlocks.isEmpty()
		    || StubHitsInstrumenter.kind(reference) == null)
			return false;
		AbstractInsnNode[] a = StubHitsInstrumenter.code(method), b = StubHitsInstrumenter.code(reference);
		if (a.length != b.length)
			return false;
		for (int i = 0; i < a.length; i++)
			if (!sameInstruction(a[i], b[i]))
				return false;
		return true;
	}

	private static ClassNode read(ZipFile zip, ZipEntry entry) throws Exception {
		ClassNode cls = new ClassNode();
		try (java.io.InputStream in = zip.getInputStream(entry)) {
			new ClassReader(in).accept(cls, ClassReader.SKIP_DEBUG | ClassReader.SKIP_FRAMES);
		}
		return cls;
	}

	public static void main(String[] args) throws Exception {
		if (args.length != 3)
			throw new IllegalArgumentException("CompareDefaults ATL.jar FRAMEWORK.jar REPORT.tsv");
		int total = 0, identical = 0, unknown = 0;
		try (ZipFile atl = new ZipFile(args[0]);
		     ZipFile android = new ZipFile(args[1]);
		     PrintWriter out = new PrintWriter(args[2], "UTF-8")) {
			out.println("Class\tMethod\tJVM descriptor\tDetector label\tComparison");
			for (Enumeration<? extends ZipEntry> e = atl.entries(); e.hasMoreElements();) {
				ZipEntry entry = e.nextElement();
				if (!entry.getName().endsWith(".class"))
					continue;
				ClassNode cls = read(atl, entry);
				if (cls.name.equals(StubHitsInstrumenter.HITS))
					continue;
				Map<String, MethodNode> methods = null;
				for (MethodNode method : cls.methods) {
					String kind = StubHitsInstrumenter.kind(method);
					if (kind == null)
						continue;
					if (methods == null) {
						methods = new HashMap<>();
						ZipEntry ref = android.getEntry(entry.getName());
						// Compiler-generated numbers change between builds.
						if (ref != null && !cls.name.matches(".*\\$[0-9].*")) {
							ClassNode framework = read(android, ref);
							if (!framework.name.equals(cls.name))
								throw new IllegalArgumentException(entry.getName());
							for (MethodNode m : framework.methods)
								methods.put(m.name + m.desc, m);
						}
					}
					MethodNode ref = methods.get(method.name + method.desc);
					String status = "review";
					if (ref == null) {
						status = "unmatched";
						unknown++;
					} else if (matches(method, ref)) {
						status = "identical";
						identical++;
					}
					total++;
					out.println(cls.name.replace('/', '.') + "\t" + method.name + "\t" + method.desc + "\t" + kind + "\t" + status);
				}
			}
			if (out.checkError())
				throw new java.io.IOException(args[2]);
		}
		System.err.printf("%d raw candidates, %d identical, %d unmatched, %d other bodies to review%n",
		    total, identical, unknown, total - unknown - identical);
	}
}
