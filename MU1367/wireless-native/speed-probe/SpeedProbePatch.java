/* SPDX-License-Identifier: GPL-3.0-or-later. Host only. */
import java.nio.file.*;
import java.util.*;
import org.objectweb.asm.*;
/** old: a class file for the unit's J9 (version 46, no frames), refused if it uses anything newer than Java 1.4.
 *  hook: one guarded call at the start of the factory dispatcher's updateDynamicVehicleInfoHighFrequent. */
public final class SpeedProbePatch implements Opcodes {
    static final String DISPATCHER = "de/esolutions/fw/dsi/carvehiclestates/DSICarVehicleStatesDispatcher";
    static final String INFO = "Lorg/dsi/ifc/carvehiclestates/DynamicVehicleInfoHighFrequent;";
    /** every JDK method the probe may use; all of them are in Java 1.4 */
    static final Set<String> JDK = new HashSet<>(Arrays.asList(
        "java/lang/Object.<init>()V", "java/lang/System.currentTimeMillis()J", "java/lang/Thread.<init>(Ljava/lang/Runnable;Ljava/lang/String;)V",
        "java/lang/Thread.setDaemon(Z)V", "java/lang/Thread.start()V", "java/lang/Thread.sleep(J)V", "java/lang/String.length()I",
        "java/lang/String.getBytes(Ljava/lang/String;)[B", "java/lang/StringBuffer.<init>(I)V", "java/lang/StringBuffer.<init>(Ljava/lang/String;)V",
        "java/lang/StringBuffer.append(I)Ljava/lang/StringBuffer;", "java/lang/StringBuffer.append(J)Ljava/lang/StringBuffer;",
        "java/lang/StringBuffer.append(F)Ljava/lang/StringBuffer;", "java/lang/StringBuffer.append(C)Ljava/lang/StringBuffer;",
        "java/lang/StringBuffer.append(Ljava/lang/String;)Ljava/lang/StringBuffer;", "java/lang/StringBuffer.toString()Ljava/lang/String;",
        "java/io/File.<init>(Ljava/lang/String;)V", "java/io/File.mkdirs()Z", "java/io/File.length()J",
        "java/io/FileOutputStream.<init>(Ljava/lang/String;Z)V", "java/io/FileOutputStream.write([B)V", "java/io/FileOutputStream.close()V"));
    static final class Old extends MethodVisitor {
        Old(MethodVisitor m) { super(ASM9, m); }
        public void visitMethodInsn(int op, String o, String n, String d, boolean itf) {
            if (o.startsWith("java") && !JDK.contains(o + "." + n + d)) throw new IllegalStateException("not on the unit: " + o + "." + n + d);
            super.visitMethodInsn(op, o, n, d, itf);
        }
        public void visitInvokeDynamicInsn(String n, String d, Handle h, Object... a) { throw new IllegalStateException("invokedynamic"); }
        public void visitLdcInsn(Object v) { if (v instanceof Type) throw new IllegalStateException("class literal"); super.visitLdcInsn(v); }
    }
    static byte[] old(byte[] raw) {
        ClassWriter w = new ClassWriter(0);
        new ClassReader(raw).accept(new ClassVisitor(ASM9, w) {
            public void visit(int v, int a, String n, String s, String sup, String[] i) { super.visit(V1_2, a, n, null, sup, i); }
            public void visitNestHost(String n) { }
            public void visitNestMember(String n) { }
            public MethodVisitor visitMethod(int a, String n, String d, String s, String[] e) { return new Old(super.visitMethod(a, n, d, null, e)); }
        }, ClassReader.SKIP_FRAMES);
        return w.toByteArray();
    }
    static byte[] hook(byte[] raw) {
        ClassReader r = new ClassReader(raw);
        if (!r.getClassName().equals(DISPATCHER)) throw new IllegalStateException(r.getClassName());
        ClassWriter w = new ClassWriter(0);
        final int[] hits = new int[1];
        r.accept(new ClassVisitor(ASM9, w) {
            public void visit(int v, int a, String n, String s, String sup, String[] i) {
                if (v != V1_5 || !sup.equals("de/esolutions/fw/dsi/base/AbstractDispatcher")) throw new IllegalStateException("factory class");
                super.visit(V1_2, a, n, s, sup, i);
            }
            public MethodVisitor visitMethod(int a, String n, String d, String s, String[] e) {
                MethodVisitor m = super.visitMethod(a, n, d, s, e);
                if (!n.equals("updateDynamicVehicleInfoHighFrequent") || !d.equals("(" + INFO + "I)V")) return m;
                if ((a & (ACC_STATIC | ACC_ABSTRACT | ACC_NATIVE)) != 0) throw new IllegalStateException("factory method");
                hits[0]++;
                return new MethodVisitor(ASM9, m) {
                    public void visitCode() {
                        super.visitCode();
                        // try { SpeedProbe.update(info, valid, instance); } catch (Throwable t) { }  also covers a class that fails to load
                        Label start = new Label(), end = new Label(), caught = new Label(), stock = new Label();
                        visitTryCatchBlock(start, end, caught, "java/lang/Throwable");
                        visitLabel(start);
                        visitVarInsn(ALOAD, 1); visitVarInsn(ILOAD, 2);
                        visitVarInsn(ALOAD, 0); visitFieldInsn(GETFIELD, DISPATCHER, "instance", "I");
                        visitMethodInsn(INVOKESTATIC, "com/cpmap/rgi/SpeedProbe", "update", "(" + INFO + "II)V", false);
                        visitLabel(end);
                        visitJumpInsn(GOTO, stock);
                        visitLabel(caught);
                        visitInsn(POP);
                        visitLabel(stock);
                    }
                    public void visitMaxs(int st, int lo) { super.visitMaxs(Math.max(st, 3), lo); }
                };
            }
        }, 0);
        if (hits[0] != 1) throw new IllegalStateException("callback not found once");
        return w.toByteArray();
    }
    public static void main(String[] a) throws Exception {
        byte[] raw = Files.readAllBytes(Paths.get(a[1]));
        Files.write(Paths.get(a[2]), a[0].equals("old") ? old(raw) : hook(raw));
    }
}
