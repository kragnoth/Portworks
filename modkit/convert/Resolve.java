import com.sun.source.tree.*;
import com.sun.source.util.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import javax.lang.model.element.*;
import javax.lang.model.type.*;
import javax.lang.model.util.*;
import javax.tools.*;

/**
 * modkit convert resolver: compiles a source tree against the OLD classpath with javac (attribution only, nothing is
 * written) and emits every reference to a Minecraft / NeoForge / Mojang member with its exact declaring class, name,
 * JVM descriptor and source spans, one JSON object per line.
 *
 *   java Resolve.java OUT.jsonl CLASSPATH SRC_ROOT [SRC_ROOT...]
 *
 * Records (t = type):
 *   ref   method/field/ctor use: k=m|f|c, o owner, n name, d desc, s/e name span, rs/re receiver span (-1 none),
 *         cs/ce whole call span, a = argument spans, st static, lv assigned-to, rt receiver type chain,
 *         loc = in-scope variables [name, type chain] (methods only)
 *   type  type name use: o internal name, s/e span of the (simple or qualified) name
 *   imp   import: o internal name (or package.* / static member), s/e span of the name
 *   ovr   method declared in the source that overrides an old-API method: o/n/d of the overridden one, s/e name span
 */
public class Resolve {
    static PrintWriter out;
    static Trees trees;
    static Elements elements;
    static Types types;
    static SourcePositions pos;

    public static void main(String[] a) throws Exception {
        out = new PrintWriter(Files.newBufferedWriter(Path.of(a[0]), StandardCharsets.UTF_8));
        List<File> files = new ArrayList<>();
        for (int i = 2; i < a.length; i++)
            try (var s = Files.walk(Path.of(a[i]))) { s.filter(p -> p.toString().endsWith(".java")).forEach(p -> files.add(p.toFile())); }
        JavaCompiler jc = ToolProvider.getSystemJavaCompiler();
        DiagnosticCollector<JavaFileObject> diags = new DiagnosticCollector<>();
        StandardJavaFileManager fm = jc.getStandardFileManager(diags, null, StandardCharsets.UTF_8);
        List<String> opts = List.of("-proc:none", "-classpath", a[1], "-Xmaxerrs", "100000", "-implicit:none", "-nowarn");
        JavacTask task = (JavacTask) jc.getTask(null, fm, diags, opts, null, fm.getJavaFileObjectsFromFiles(files));
        trees = Trees.instance(task);
        elements = task.getElements();
        types = task.getTypes();
        pos = trees.getSourcePositions();
        Iterable<? extends CompilationUnitTree> units = task.parse();
        try { task.analyze(); } catch (Throwable t) { System.err.println("analyze: " + t); }
        int errs = 0;
        for (var d : diags.getDiagnostics()) if (d.getKind() == Diagnostic.Kind.ERROR) errs++;
        System.err.println("resolve: " + files.size() + " files, " + errs + " compile errors against the old classpath (unresolved refs are skipped)");
        for (CompilationUnitTree cu : units) new Walker(cu).scan(cu, null);
        out.close();
    }

    static boolean ours(String internal) {
        return internal != null && (internal.startsWith("net/minecraft/") || internal.startsWith("net/neoforged/") || internal.startsWith("com/mojang/"));
    }

    static String internal(TypeElement te) {
        return elements.getBinaryName(te).toString().replace('.', '/');
    }

    static String desc(TypeMirror t) {
        t = types.erasure(t);
        switch (t.getKind()) {
            case BOOLEAN: return "Z"; case BYTE: return "B"; case CHAR: return "C"; case SHORT: return "S";
            case INT: return "I"; case LONG: return "J"; case FLOAT: return "F"; case DOUBLE: return "D"; case VOID: return "V";
            case ARRAY: return "[" + desc(((ArrayType) t).getComponentType());
            case DECLARED: return "L" + internal((TypeElement) ((DeclaredType) t).asElement()) + ";";
            default: return "Ljava/lang/Object;";
        }
    }

    static String mdesc(ExecutableElement m) {
        StringBuilder b = new StringBuilder("(");
        for (VariableElement p : m.getParameters()) b.append(desc(p.asType()));
        return b.append(')').append(desc(m.getReturnType())).toString();
    }

    /** Erased type + its superclass chain (internal names), for picking variables of a needed type. */
    static List<String> chain(TypeMirror t) {
        List<String> out = new ArrayList<>();
        if (t == null) return out;
        t = types.erasure(t);
        int guard = 0;
        while (t.getKind() == TypeKind.DECLARED && guard++ < 12) {
            TypeElement te = (TypeElement) ((DeclaredType) t).asElement();
            String n = internal(te);
            if (n.equals("java/lang/Object")) break;
            out.add(n);
            for (TypeMirror i : te.getInterfaces()) {
                TypeMirror ie = types.erasure(i);
                if (ie.getKind() == TypeKind.DECLARED) {
                    String in = internal((TypeElement) ((DeclaredType) ie).asElement());
                    if (ours(in) && out.size() < 20) out.add(in);
                }
            }
            t = types.erasure(te.getSuperclass());
        }
        return out;
    }

    static String q(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            if (c == '"' || c == '\\') b.append('\\').append(c);
            else if (c < 0x20) b.append(String.format("\\u%04x", (int) c));
            else b.append(c);
        }
        return b.append('"').toString();
    }

    static String jlist(List<String> l) {
        StringBuilder b = new StringBuilder("[");
        for (int i = 0; i < l.size(); i++) { if (i > 0) b.append(','); b.append(q(l.get(i))); }
        return b.append(']').toString();
    }

    static class Walker extends TreePathScanner<Void, Void> {
        final CompilationUnitTree cu;
        final String file;

        Walker(CompilationUnitTree cu) {
            this.cu = cu;
            this.file = cu.getSourceFile().toUri().getPath();
        }

        long start(Tree t) { return pos.getStartPosition(cu, t); }
        long end(Tree t) { return pos.getEndPosition(cu, t); }

        void emit(String s) { out.println("{\"f\":" + q(file) + "," + s + "}"); }

        Element el(Tree t) {
            try { return trees.getElement(new TreePath(getCurrentPath(), t)); } catch (Throwable e) { return null; }
        }

        String locals(TreePath p) {
            StringBuilder b = new StringBuilder("[");
            int n = 0;
            try {
                Scope sc = trees.getScope(p);
                Set<String> seen = new HashSet<>();
                for (Scope s = sc; s != null && n < 40; s = s.getEnclosingScope()) {
                    for (Element e : s.getLocalElements()) {
                        if (!(e instanceof VariableElement) || !seen.add(e.getSimpleName().toString())) continue;
                        List<String> ch = chain(e.asType());
                        if (ch.isEmpty() || !ours(ch.get(0))) continue;
                        if (n++ > 0) b.append(',');
                        b.append('[').append(q(e.getSimpleName().toString())).append(',').append(jlist(ch)).append(']');
                    }
                }
                TypeElement cls = sc.getEnclosingClass();
                if (cls != null) {
                    if (n++ > 0) b.append(',');
                    b.append("[\"this\",").append(jlist(chain(cls.asType()))).append(']');
                    for (VariableElement f : ElementFilter.fieldsIn(elements.getAllMembers(cls))) {
                        if (n > 40 || seen.contains(f.getSimpleName().toString())) continue;
                        List<String> ch = chain(f.asType());
                        if (ch.isEmpty() || !ours(ch.get(0))) continue;
                        boolean stat = f.getModifiers().contains(Modifier.STATIC);
                        if (n++ > 0) b.append(',');
                        b.append('[').append(q((stat ? "static " : "") + f.getSimpleName())).append(',').append(jlist(ch)).append(']');
                    }
                }
            } catch (Throwable t) { /* scope unavailable for broken code */ }
            return b.append(']').toString();
        }

        void ref(Element e, Tree nameTree, String name, ExpressionTree recv, List<? extends ExpressionTree> args, Tree whole, boolean assigned) {
            if (e == null) return;
            Element owner = e.getEnclosingElement();
            if (!(owner instanceof TypeElement te)) return;
            String o = internal(te);
            if (!ours(o)) return;
            String k, d;
            if (e instanceof ExecutableElement m) {
                k = m.getKind() == ElementKind.CONSTRUCTOR ? "c" : "m";
                d = mdesc(m);
            } else if (e instanceof VariableElement) {
                if (e.getKind() != ElementKind.FIELD && e.getKind() != ElementKind.ENUM_CONSTANT) return;
                k = "f";
                d = desc(e.asType());
            } else return;
            long ne = end(nameTree), ns = ne - name.length();
            if (nameTree instanceof IdentifierTree || nameTree instanceof NewClassTree) { ns = start(nameTree); ne = ns + name.length(); }
            StringBuilder b = new StringBuilder();
            b.append("\"t\":\"ref\",\"k\":\"").append(k).append("\",\"o\":").append(q(o)).append(",\"n\":").append(q(e.getKind() == ElementKind.CONSTRUCTOR ? "<init>" : e.getSimpleName().toString()))
                .append(",\"d\":").append(q(d)).append(",\"s\":").append(ns).append(",\"e\":").append(ne)
                .append(",\"st\":").append(e.getModifiers().contains(Modifier.STATIC)).append(",\"lv\":").append(assigned);
            if (recv != null) {
                b.append(",\"rs\":").append(start(recv)).append(",\"re\":").append(end(recv));
                try {
                    TypeMirror rt = trees.getTypeMirror(new TreePath(getCurrentPath(), recv));
                    b.append(",\"rt\":").append(jlist(chain(rt)));
                } catch (Throwable t) { /* ignore */ }
            }
            if (whole != null) b.append(",\"cs\":").append(start(whole)).append(",\"ce\":").append(end(whole));
            if (args != null) {
                b.append(",\"a\":[");
                for (int i = 0; i < args.size(); i++) { if (i > 0) b.append(','); b.append('[').append(start(args.get(i))).append(',').append(end(args.get(i))).append(']'); }
                b.append(']');
            }
            if (k.equals("m") || k.equals("c")) b.append(",\"loc\":").append(locals(getCurrentPath()));
            emit(b.toString());
        }

        @Override public Void visitImport(ImportTree it, Void v) {
            Tree q = it.getQualifiedIdentifier();
            String text = q.toString();
            Element e = null;
            try { e = trees.getElement(new TreePath(new TreePath(getCurrentPath(), q), q)); } catch (Throwable t) { }
            String o = null;
            if (e instanceof TypeElement te) o = internal(te);
            else if (!text.endsWith(".*")) {
                // static member import or unresolved: report the dotted text
                o = text.replace('.', '/');
            }
            if (o != null && ours(o) || text.startsWith("net.minecraft") || text.startsWith("net.neoforged") || text.startsWith("com.mojang"))
                emit("\"t\":\"imp\",\"o\":" + q(o == null ? text : o) + ",\"text\":" + q(text) + ",\"static\":" + it.isStatic() + ",\"s\":" + start(q) + ",\"e\":" + end(q));
            return null;
        }

        @Override public Void visitMethodInvocation(MethodInvocationTree t, Void v) {
            ExpressionTree sel = t.getMethodSelect();
            Element e = el(sel);
            if (sel instanceof MemberSelectTree ms) ref(e, ms, ms.getIdentifier().toString(), ms.getExpression(), t.getArguments(), t, false);
            else if (sel instanceof IdentifierTree id && !id.getName().contentEquals("super") && !id.getName().contentEquals("this"))
                ref(e, id, id.getName().toString(), null, t.getArguments(), t, false);
            else if (sel instanceof IdentifierTree id) ref(e, id, id.getName().toString(), null, t.getArguments(), t, false);
            return super.visitMethodInvocation(t, v);
        }

        @Override public Void visitNewClass(NewClassTree t, Void v) {
            Element e = el(t);
            ref(e, t.getIdentifier(), t.getIdentifier().toString(), t.getEnclosingExpression(), t.getArguments(), t, false);
            return super.visitNewClass(t, v);
        }

        boolean assigned(Tree t) {
            Tree parent = getCurrentPath().getParentPath() == null ? null : getCurrentPath().getParentPath().getLeaf();
            return parent instanceof AssignmentTree as && as.getVariable() == t || parent instanceof CompoundAssignmentTree ca && ca.getVariable() == t;
        }

        @Override public Void visitMemberSelect(MemberSelectTree t, Void v) {
            Element e = el(t);
            if (e instanceof VariableElement) ref(e, t, t.getIdentifier().toString(), t.getExpression(), null, t, assigned(t));
            else if (e instanceof TypeElement te && ours(internal(te)) && !(getCurrentPath().getParentPath().getLeaf() instanceof ImportTree))
                emit("\"t\":\"type\",\"o\":" + q(internal(te)) + ",\"q\":true,\"s\":" + start(t) + ",\"e\":" + end(t));
            return super.visitMemberSelect(t, v);
        }

        @Override public Void visitIdentifier(IdentifierTree t, Void v) {
            Element e = el(t);
            if (e instanceof VariableElement && (e.getKind() == ElementKind.FIELD || e.getKind() == ElementKind.ENUM_CONSTANT))
                ref(e, t, t.getName().toString(), null, null, t, assigned(t));
            else if (e instanceof TypeElement te && ours(internal(te)))
                emit("\"t\":\"type\",\"o\":" + q(internal(te)) + ",\"q\":false,\"s\":" + start(t) + ",\"e\":" + end(t));
            return super.visitIdentifier(t, v);
        }

        @Override public Void visitMethod(MethodTree mt, Void v) {
            Element e = el(mt);
            if (e instanceof ExecutableElement m && m.getKind() == ElementKind.METHOD && !m.getModifiers().contains(Modifier.STATIC)) {
                TypeElement cls = (TypeElement) m.getEnclosingElement();
                ExecutableElement over = findOverridden(m, cls);
                if (over != null) {
                    String o = internal((TypeElement) over.getEnclosingElement());
                    // name span: search the method name after the modifiers/return type
                    long s = start(mt), ee = end(mt);
                    String src = "";
                    try { src = cu.getSourceFile().getCharContent(true).subSequence((int) s, (int) Math.min(ee, s + 400)).toString(); } catch (IOException ex) { }
                    int idx = src.indexOf(mt.getName().toString() + "(");
                    if (idx < 0) idx = src.indexOf(mt.getName().toString());
                    long ns = idx < 0 ? -1 : s + idx;
                    StringBuilder ps = new StringBuilder("[");
                    for (int i = 0; i < mt.getParameters().size(); i++) {
                        VariableTree p = mt.getParameters().get(i);
                        if (i > 0) ps.append(',');
                        ps.append('[').append(start(p)).append(',').append(end(p)).append(']');
                    }
                    ps.append(']');
                    emit("\"t\":\"ovr\",\"o\":" + q(o) + ",\"n\":" + q(over.getSimpleName().toString()) + ",\"d\":" + q(mdesc(over))
                        + ",\"s\":" + ns + ",\"e\":" + (ns < 0 ? -1 : ns + mt.getName().length()) + ",\"ps\":" + ps
                        + ",\"cls\":" + q(internal(cls)));
                }
            }
            return super.visitMethod(mt, v);
        }

        ExecutableElement findOverridden(ExecutableElement m, TypeElement cls) {
            Deque<TypeMirror> todo = new ArrayDeque<>();
            todo.add(cls.getSuperclass());
            todo.addAll(cls.getInterfaces());
            Set<String> seen = new HashSet<>();
            while (!todo.isEmpty()) {
                TypeMirror t = types.erasure(todo.poll());
                if (t.getKind() != TypeKind.DECLARED) continue;
                TypeElement te = (TypeElement) ((DeclaredType) t).asElement();
                if (!seen.add(te.toString())) continue;
                if (ours(internal(te)))
                    for (ExecutableElement c : ElementFilter.methodsIn(te.getEnclosedElements()))
                        if (c.getSimpleName().equals(m.getSimpleName()) && elements.overrides(m, c, cls)) return c;
                todo.add(te.getSuperclass());
                todo.addAll(te.getInterfaces());
            }
            return null;
        }
    }
}
