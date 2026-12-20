import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.zip.*;
import org.objectweb.asm.*;

/**
 * modkit mapdb extractor: dumps classes, members and per-method references from jars as TSV (one jar set per version).
 *   java -cp asm.jar Extract.java out.tsv.gz a.jar b.jar ...
 * Lines:  C name super ifaces access
 *         F owner name desc access
 *         M owner name desc access ninsn refs strings
 * refs = '|'-separated "kind:owner.name:desc" (kind i=invoke, g=field get/put, n=new, t=type check/cast) with "*count".
 * Only net/minecraft and net/neoforged classes are kept.
 */
public class Extract {
    static PrintWriter out;

    public static void main(String[] a) throws Exception {
        out = new PrintWriter(new OutputStreamWriter(new GZIPOutputStream(new FileOutputStream(a[0])), StandardCharsets.UTF_8));
        for (int i = 1; i < a.length; i++) {
            try (ZipFile z = new ZipFile(a[i])) {
                for (Enumeration<? extends ZipEntry> e = z.entries(); e.hasMoreElements();) {
                    ZipEntry en = e.nextElement();
                    String n = en.getName();
                    if (!n.endsWith(".class") || !(n.startsWith("net/minecraft/") || n.startsWith("net/neoforged/") || n.startsWith("com/mojang/"))) continue;
                    try (InputStream in = z.getInputStream(en)) { new ClassReader(in).accept(new CV(), ClassReader.SKIP_FRAMES | ClassReader.SKIP_DEBUG); }
                }
            }
        }
        out.close();
    }

    static String clean(String s) { return s.replace('\t', ' ').replace('\n', ' ').replace('|', '/'); }

    static class CV extends ClassVisitor {
        String owner;
        CV() { super(Opcodes.ASM9); }
        @Override public void visit(int v, int acc, String name, String sig, String sup, String[] ifs) {
            owner = name;
            out.println("C\t" + name + "\t" + (sup == null ? "" : sup) + "\t" + String.join(",", ifs == null ? new String[0] : ifs) + "\t" + acc);
        }
        @Override public FieldVisitor visitField(int acc, String name, String desc, String sig, Object val) {
            out.println("F\t" + owner + "\t" + name + "\t" + desc + "\t" + acc);
            return null;
        }
        @Override public MethodVisitor visitMethod(int acc, String name, String desc, String sig, String[] ex) {
            return new MV(owner, name, desc, acc);
        }
    }

    static class MV extends MethodVisitor {
        final String owner, name, desc; final int acc;
        final Map<String, Integer> refs = new LinkedHashMap<>();
        final List<String> strings = new ArrayList<>();
        int n;
        MV(String o, String nm, String d, int a) { super(Opcodes.ASM9); owner = o; name = nm; desc = d; acc = a; }
        void ref(String r) { refs.merge(r, 1, Integer::sum); }
        @Override public void visitMethodInsn(int op, String o, String nm, String d, boolean itf) { n++; ref("i:" + o + "." + nm + ":" + d); }
        @Override public void visitFieldInsn(int op, String o, String nm, String d) { n++; ref("g:" + o + "." + nm + ":" + d); }
        @Override public void visitTypeInsn(int op, String t) { n++; ref((op == Opcodes.NEW ? "n:" : "t:") + t); }
        @Override public void visitInvokeDynamicInsn(String nm, String d, Handle bsm, Object... args) {
            n++;
            for (Object x : args) if (x instanceof Handle h) ref("i:" + h.getOwner() + "." + h.getName() + ":" + h.getDesc());
        }
        @Override public void visitLdcInsn(Object v) { n++; if (v instanceof String s && s.length() < 80 && strings.size() < 8) strings.add(clean(s)); }
        @Override public void visitInsn(int op) { n++; }
        @Override public void visitVarInsn(int op, int v) { n++; }
        @Override public void visitIntInsn(int op, int v) { n++; }
        @Override public void visitJumpInsn(int op, Label l) { n++; }
        @Override public void visitEnd() {
            StringBuilder b = new StringBuilder();
            for (var e : refs.entrySet()) { if (b.length() > 0) b.append('|'); b.append(e.getKey()); if (e.getValue() > 1) b.append('*').append(e.getValue()); }
            out.println("M\t" + owner + "\t" + name + "\t" + desc + "\t" + acc + "\t" + n + "\t" + b + "\t" + String.join("|", strings));
        }
    }
}
