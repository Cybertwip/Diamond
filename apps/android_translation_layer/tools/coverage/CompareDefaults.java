// SPDX-License-Identifier: GPL-3.0-only
import java.io.BufferedReader;
import java.io.PrintWriter;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.HexFormat;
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
	// org.robolectric:android-all:16-robolectric-13921718-2, not an SDK stub archive.
	private static final String REFERENCE_SHA512 =
	    "69e2f366ad1886371126b0c871f8389ca0dcaffba81fd81e1bf9a57151f20e15"
	    + "d3a479ebe5b727223f3db6b85372a671e8993e13160821776b20c76dd1717906";

	static void verifyReference(Path file) throws Exception {
		MessageDigest digest = MessageDigest.getInstance("SHA-512");
		try (java.io.InputStream in = Files.newInputStream(file)) {
			byte[] buffer = new byte[65536];
			for (int n; (n = in.read(buffer)) != -1;) digest.update(buffer, 0, n);
		}
		if (!REFERENCE_SHA512.equals(HexFormat.of().formatHex(digest.digest())))
			throw new IllegalArgumentException("Expected android-all 16-robolectric-13921718-2");
	}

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
		if (args.length != 4)
			throw new IllegalArgumentException("CompareDefaults ATL.jar FRAMEWORK.jar REPORT.tsv stub-hits.tsv");
		verifyReference(Path.of(args[1]));
		Path report = Path.of(args[2]);
		if (Files.exists(report))
			for (int i : new int[]{0, 1, 3})
				if (Files.isSameFile(report, Path.of(args[i])))
					throw new IllegalArgumentException("Report would overwrite an input");
		Path temp = Files.createTempFile(report.toAbsolutePath().getParent(), "comparison", ".tmp");
		int total = 0, identical = 0, unknown = 0;
		try {
			try (ZipFile atl = new ZipFile(args[0]);
			     ZipFile android = new ZipFile(args[1]);
			     BufferedReader raw = Files.newBufferedReader(Path.of(args[3]));
			     PrintWriter out = new PrintWriter(Files.newBufferedWriter(temp))) {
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
						String row = cls.name.replace('/', '.') + "\t" + method.name + "\t" + method.desc + "\t" + kind;
						if (!(total + "\t" + row).equals(raw.readLine()))
							throw new IllegalArgumentException("Detector table mismatch at candidate " + total);
						out.println(row + "\t" + status);
						total++;
					}
				}
				if (total == 0 || raw.readLine() != null)
					throw new IllegalArgumentException("Empty or incomplete coverage inventory");
				if (out.checkError())
					throw new java.io.IOException(args[2]);
			}
			Files.move(temp, report, java.nio.file.StandardCopyOption.REPLACE_EXISTING);
		} finally {
			Files.deleteIfExists(temp);
		}
		System.err.printf("%d raw candidates, %d identical, %d unresolved (%d unmatched, %d other bodies to review)%n",
		    total, identical, total - identical, unknown, total - unknown - identical);
	}
}
