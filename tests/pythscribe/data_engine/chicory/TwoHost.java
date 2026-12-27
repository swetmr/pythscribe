// The Chicory leg of the two-host engine gate (tests/pythscribe/data_engine/test_two_host.py).
//
// Usage: java -cp <chicory jars>:<classes> TwoHost <leg> <case-file>...
//   <leg>  interp (the Chicory interpreter) | compiler (Chicory's MachineFactoryCompiler, Wasm to JVM bytecode)
//
// A case file holds `key=value` lines: `id`, `module` (a .wasm path), `mode` (`batch` or `instantiate`) and, for a
// batch, `export`, `inbatch` (a path to the InBatch image), `allocs` (the sizes the host allocates, in order),
// `outrecord_size`, `out_result` (the byte offset of the result descriptor in the OutRecord), `utf8_tag` and
// `status_globals` (the status globals the host clears before the call). The harness follows the pip host's crossing
// (runtime._Instance.call_batch): each allocation aligns `__heap_ptr` up to 8 and asks `__alloc` for the size rounded
// up to 8, the image goes at the first pointer, a zeroed OutRecord at the second, and the export is called with both.
//
// Which engine ran is OBSERVED, never taken from <leg>: every instance carries an ExecutionListener (the interpreter's
// per-instruction hook; compiled code never calls it), and the record reports `machine` (the class of
// Instance.getMachine()), `machine_loader` (the class of the loader that defined it) and `interp_steps` (instructions
// the interpreter executed from instantiation to the end of the case). <leg> is echoed as `requested` only; the Python
// side derives the engine from the observations (test_two_host.observed_engine).
//
// Output: one line per case, tab-separated `key=value` fields. Numbers are decimal; bytes and text are lowercase hex
// (text as UTF-8), so no field needs escaping. The harness only observes: it decodes nothing beyond the result
// descriptor it needs to find the result buffers, and the comparison is the Python side's.
import com.dylibso.chicory.compiler.MachineFactoryCompiler;
import com.dylibso.chicory.runtime.ExportFunction;
import com.dylibso.chicory.runtime.GlobalInstance;
import com.dylibso.chicory.runtime.Instance;
import com.dylibso.chicory.runtime.Memory;
import com.dylibso.chicory.wasm.Parser;
import com.dylibso.chicory.wasm.WasmModule;
import com.dylibso.chicory.wasm.types.Export;
import com.dylibso.chicory.wasm.types.ExportSection;
import com.dylibso.chicory.wasm.types.ExternalType;
import com.dylibso.chicory.wasm.types.FunctionType;
import com.dylibso.chicory.wasm.types.Import;
import com.dylibso.chicory.wasm.types.ImportSection;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public final class TwoHost {
    private static final HexFormat HEX = HexFormat.of();

    public static void main(String[] args) throws Exception {
        if (args.length < 2 || !(args[0].equals("interp") || args[0].equals("compiler"))) {
            System.err.println("usage: TwoHost interp|compiler <case-file>...");
            System.exit(2);
        }
        String leg = args[0];
        for (int i = 1; i < args.length; i++) {
            Map<String, String> c = readCase(Path.of(args[i]));
            Map<String, String> out = new LinkedHashMap<>();
            out.put("id", c.get("id"));
            out.put("requested", leg);
            try {
                run(leg, c, out);
            } catch (Throwable t) {
                out.put("harness_error", text(t.getClass().getName() + ": " + t.getMessage()));
            }
            StringBuilder sb = new StringBuilder();
            for (Map.Entry<String, String> e : out.entrySet()) {
                if (sb.length() > 0) sb.append('\t');
                sb.append(e.getKey()).append('=').append(e.getValue());
            }
            System.out.println(sb);
        }
    }

    private static Map<String, String> readCase(Path p) throws Exception {
        Map<String, String> m = new LinkedHashMap<>();
        for (String line : Files.readAllLines(p, StandardCharsets.UTF_8)) {
            if (line.isEmpty()) continue;
            int i = line.indexOf('=');
            if (i < 0) throw new IllegalArgumentException("malformed case line: " + line);
            m.put(line.substring(0, i), line.substring(i + 1));
        }
        return m;
    }

    private static String text(String s) {
        return HEX.formatHex(String.valueOf(s).getBytes(StandardCharsets.UTF_8));
    }

    private static String need(Map<String, String> c, String k) {
        String v = c.get(k);
        if (v == null) throw new IllegalArgumentException("case " + c.get("id") + " has no `" + k + "`");
        return v;
    }

    private static String sha256(byte[] b) throws Exception {
        return HEX.formatHex(MessageDigest.getInstance("SHA-256").digest(b));
    }

    private static byte[] wholeMemory(Memory mem) {
        return mem.readBytes(0, mem.pages() * Memory.PAGE_SIZE);
    }

    private static void run(String leg, Map<String, String> c, Map<String, String> out) throws Exception {
        WasmModule mod = Parser.parse(Files.readAllBytes(Path.of(need(c, "module"))));

        // the import section as this host parses it (module.name.kind, in order)
        ImportSection is = mod.importSection();
        List<String> imports = new ArrayList<>();
        for (int i = 0; i < is.importCount(); i++) {
            Import imp = is.getImport(i);
            imports.add(imp.module() + "." + imp.name() + "." + imp.importType().name().toLowerCase());
        }
        out.put("imports", text(String.join(",", imports)));

        Instance inst;
        long[] steps = {0};
        try {
            Instance.Builder b = Instance.builder(mod).withUnsafeExecutionListener((ins, stack) -> steps[0]++);
            if (leg.equals("compiler")) b = b.withMachineFactory(MachineFactoryCompiler::compile);
            inst = b.build();
        } catch (Throwable t) {
            out.put("instantiate_error", text(t.getClass().getName() + ": " + t.getMessage()));
            return;
        }
        out.put("instantiated", "1");
        try {
            body(mod, is, inst, c, out);
        } finally {
            Class<?> m = inst.getMachine().getClass();
            out.put("machine", m.getName());
            out.put("machine_loader", m.getClassLoader() == null ? "-" : m.getClassLoader().getClass().getName());
            out.put("interp_steps", Long.toString(steps[0]));
        }
    }

    private static void body(WasmModule mod, ImportSection is, Instance inst, Map<String, String> c,
                             Map<String, String> out) throws Exception {
        if (need(c, "mode").equals("instantiate")) return;

        Memory mem = inst.memory();
        GlobalInstance hp = inst.exports().global("__heap_ptr");
        ExportFunction alloc = inst.export("__alloc");
        String export = need(c, "export");
        ExportFunction fn = inst.export(export);
        FunctionType ft = mod.typeSection().getType(mod.functionSection().getFunctionType(
                exportIndex(mod.exportSection(), export) - is.count(ExternalType.FUNCTION)));
        out.put("result_types", text(ft.returns().toString()));

        byte[] init = wholeMemory(mem);
        out.put("init_pages", Integer.toString(mem.pages()));
        out.put("init_mem_sha256", sha256(init));
        out.put("init_heap_ptr", Long.toString(hp.getValue()));

        List<Long> ptrs = new ArrayList<>();
        for (String s : need(c, "allocs").split(",")) {
            long size = Long.parseLong(s);
            hp.setValue((hp.getValue() + 7) & ~7L);
            ptrs.add(alloc.apply((size + 7) & ~7L)[0]);
        }
        out.put("ptrs", ptrs.toString().replace(" ", "").replace("[", "").replace("]", ""));
        byte[] image = Files.readAllBytes(Path.of(need(c, "inbatch")));
        int recSize = Integer.parseInt(need(c, "outrecord_size"));
        long base = ptrs.get(0), rec = ptrs.get(1);
        mem.write((int) base, image);
        mem.write((int) rec, new byte[recSize]);
        String sg = c.getOrDefault("status_globals", "");
        for (String g : sg.isEmpty() ? new String[0] : sg.split(",")) {
            if (hasExport(mod.exportSection(), g, ExternalType.GLOBAL)) inst.exports().global(g).setValue(0L);
        }
        out.put("pre_mem_sha256", sha256(wholeMemory(mem)));

        long[] r;
        try {
            r = fn.apply(base, rec);
        } catch (Throwable t) {
            out.put("trap", text(t.getClass().getName() + ": " + t.getMessage()));
            r = null;
        }
        if (r != null) {
            StringBuilder rs = new StringBuilder();
            for (long v : r) rs.append(rs.length() > 0 ? "," : "").append(v);
            out.put("ret", rs.toString());
        }

        byte[] orec = mem.readBytes((int) rec, recSize);
        out.put("outrecord", HEX.formatHex(orec));
        ByteBuffer bb = ByteBuffer.wrap(orec).order(ByteOrder.LITTLE_ENDIAN);
        int o = Integer.parseInt(need(c, "out_result"));
        long tag = Integer.toUnsignedLong(bb.getInt(o));
        long n = Integer.toUnsignedLong(bb.getInt(o + 8));
        long vptr = Integer.toUnsignedLong(bb.getInt(o + 16));
        long optr = Integer.toUnsignedLong(bb.getInt(o + 20));
        long dptr = Integer.toUnsignedLong(bb.getInt(o + 24));
        long dlen = Integer.toUnsignedLong(bb.getInt(o + 28));
        long size = (long) mem.pages() * Memory.PAGE_SIZE;
        boolean utf8 = tag == Long.parseLong(need(c, "utf8_tag"));
        long vlen = (n + 7) / 8, olen = 4 * (n + 1);
        if (dptr + dlen > size || (vptr != 0 && vptr + vlen > size) || (utf8 && optr + olen > size)) {
            out.put("descriptor_error", "1");
        } else {
            out.put("data", dlen > 0 ? HEX.formatHex(mem.readBytes((int) dptr, (int) dlen)) : "");
            out.put("validity", vptr != 0 ? HEX.formatHex(mem.readBytes((int) vptr, (int) vlen)) : "-");
            out.put("offsets", utf8 ? HEX.formatHex(mem.readBytes((int) optr, (int) olen)) : "-");
        }

        out.put("post_pages", Integer.toString(mem.pages()));
        out.put("post_mem_sha256", sha256(wholeMemory(mem)));
        // every exported global, by name, with its type, as raw bits (an f64 global's bits, never its rounded value)
        List<String> globals = new ArrayList<>();
        ExportSection es = mod.exportSection();
        for (int i = 0; i < es.exportCount(); i++) {
            Export e = es.getExport(i);
            if (e.exportType() == ExternalType.GLOBAL) {
                GlobalInstance g = inst.exports().global(e.name());
                globals.add(e.name() + ":" + g.getType() + ":" + g.getValue());
            }
        }
        globals.sort(null);
        out.put("globals", text(String.join(",", globals)));
    }

    private static boolean hasExport(ExportSection es, String name, ExternalType t) {
        for (int i = 0; i < es.exportCount(); i++) {
            Export e = es.getExport(i);
            if (e.name().equals(name) && e.exportType() == t) return true;
        }
        return false;
    }

    private static int exportIndex(ExportSection es, String name) {
        for (int i = 0; i < es.exportCount(); i++) {
            Export e = es.getExport(i);
            if (e.name().equals(name) && e.exportType() == ExternalType.FUNCTION) return (int) e.index();
        }
        throw new IllegalArgumentException("no function export `" + name + "`");
    }
}
