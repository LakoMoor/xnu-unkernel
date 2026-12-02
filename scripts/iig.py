#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause
"""A small stand-in for Apple's iig (IOKit Interface Generator).

iig turns a DriverKit interface definition (.iig: C++ class declarations
with annotations such as LOCAL, LOCALONLY, KERNEL, NATIVE, TYPE(...)) into
a header and an implementation (.iig.cpp).  XNU's build runs it on
iokit/DriverKit/*.iig.  Apple ships iig only with Xcode, so this script
produces the kernel side of that output from the same input, using clang's
JSON AST:

  header  the .iig text with every class definition replaced by
          - for classes the kernel already declares (IOService, OSObject,
            ...): the <Class>_Methods / <Class>_KernelMethods macros that
            OSDeclare...WithDispatch() expands inside the class, and
          - for NATIVE classes (IODispatchQueue, OSAction, ...): the class
            itself;
          plus <Class>_<Method>_Args for every interface method.
  impl    metaclass definitions for NATIVE classes, Dispatch()/_Dispatch(),
          and client stubs for the interface methods the kernel does not
          define itself.

The wasm kernel runs no DriverKit extensions, so there is no RPC
marshalling: a stub calls the kernel's <Method>_Impl() when the kernel has
one and returns kIOReturnUnsupported otherwise, and Dispatch() of a
message from user space returns kIOReturnUnsupported.

usage: iig.py --def X.iig --header X.h --impl X.iig.cpp
              --kernel-src DIR... -- <clang args>
"""
import argparse, json, os, re, subprocess, sys

ANN_MACROS = ("KERNEL", "NATIVE", "LOCALONLY", "LOCALHOST", "LOCAL", "REMOTE",
              "INVOKEREPLY", "REPLY", "PORTMAKESEND", "PORTCOPYSEND", "TARGET",
              "SERIALIZABLE", "CONCRETE")
ANN_FUNCS = ("TYPE", "EXTENDS", "QUEUENAME")


def strip_annotations(text):
    for f in ANN_FUNCS:
        text = re.sub(r"\b%s\s*\([^()]*\)" % f, "", text)
    for m in ANN_MACROS:
        text = re.sub(r"\b%s\b" % m, "", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def annotations_in(text):
    anns = set()
    for m in ANN_MACROS:
        if re.search(r"\b%s\b" % m, text):
            anns.add(m.lower())
    for f in ANN_FUNCS:
        for a in re.findall(r"\b%s\s*\(([^()]*)\)" % f, text):
            anns.add("%s=%s" % (f.lower(), a.strip()))
    return anns


class Method:
    def __init__(self, name, ret, params, static, virtual, pure, const, override, anns):
        self.name, self.ret, self.params = name, ret, params
        self.static, self.virtual, self.pure, self.const = static, virtual, pure, const
        self.override, self.anns = override, anns

    def param_decl(self, defaults=True):
        ps = []
        for p in self.params:
            ps.append(p["text"] if defaults else p["nodefault"])
        return ", ".join(ps)

    def arg_names(self):
        return ", ".join(p["name"] for p in self.params)


class Class:
    def __init__(self, name):
        self.name = name
        self.main = False
        self.base = None
        self.anns = set()
        self.methods = []
        self.begin = self.end = None
        self.extends = None


def run_clang(defn, clang, cargs):
    cmd = [clang, "-x", "c++", "-std=gnu++2b", "-D__IIG=1", "-fsyntax-only",
           "-Wno-everything", "-Xclang", "-ast-dump=json"] + cargs + [defn]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        sys.exit("iig: clang failed on %s:\n%s" % (defn, p.stderr[-3000:]))
    return json.loads(p.stdout)


def loc_off(loc):
    """Offset of a location in the main file (expansion side of macros)."""
    if "expansionLoc" in loc:
        loc = loc["expansionLoc"]
    if loc.get("includedFrom") or ("file" in loc and loc.get("_main") is False):
        return None
    return loc.get("offset"), loc.get("tokLen", 0)


def in_main(loc, main):
    if "expansionLoc" in loc:
        loc = loc["expansionLoc"]
    return "includedFrom" not in loc and loc.get("file", main) == main


def collect(ast, src, main):
    classes = []
    files = {main: src}

    def source(f):
        if f not in files:
            files[f] = open(f, errors="replace").read()
        return files[f]
    # clang's JSON omits "file" when it is unchanged from the previous node;
    # track the current file while walking in document order.
    state = {"file": None}

    def note(loc):
        for k in ("spellingLoc", "expansionLoc"):
            if k in loc:
                note(loc[k])
        if "file" in loc:
            state["file"] = loc["file"]

    def track(n):
        r = n.get("range", {})
        if "begin" in r:
            note(r["begin"])
        if "loc" in n:
            note(n["loc"])

    def text(rng):
        b = rng["begin"]
        e = rng["end"]
        b = b.get("expansionLoc", b)
        e = e.get("expansionLoc", e)
        return state["src"][b["offset"]: e["offset"] + e.get("tokLen", 0)]

    def walk(n, top):
        track(n)
        if top and n.get("kind") == "CXXRecordDecl" and n.get("completeDefinition") \
                and n.get("tagUsed") == "class" and state["file"]:
            state["src"] = source(state["file"])
            c = make_class(n)
            c.main = state["file"] == main
            classes.append(c)
            return
        for c in n.get("inner", []) or []:
            walk(c, top and n.get("kind") in ("TranslationUnitDecl", "LinkageSpecDecl"))

    def make_class(n):
        c = Class(n["name"])
        r = n["range"]
        b = r["begin"].get("expansionLoc", r["begin"])
        e = r["end"].get("expansionLoc", r["end"])
        c.begin, c.end = b["offset"], e["offset"] + e.get("tokLen", 0)
        head = state["src"][c.begin: state["src"].index("{", c.begin)]
        c.anns = annotations_in(head)
        for a in c.anns:
            if a.startswith("extends="):
                c.extends = a.split("=", 1)[1]
        for b_ in n.get("bases", []) or []:
            c.base = b_["type"]["qualType"]
        for m in n.get("inner", []) or []:
            if m.get("kind") != "CXXMethodDecl" or m.get("isImplicit"):
                continue
            c.methods.append(make_method(m))
        return c

    def make_method(m):
        rng = m["range"]
        full = text(rng)
        name = m["name"]
        # attributes after the parameter list may lie past the range: scan to ';'
        e = rng["end"].get("expansionLoc", rng["end"])
        tail_end = state["src"].find(";", e["offset"])
        tail = state["src"][e["offset"]: tail_end if tail_end >= 0 else e["offset"]]
        anns = annotations_in(full + " " + tail)
        override = any(x.get("kind") == "OverrideAttr" for x in m.get("inner", []))
        # return type: the text before the method name
        pre = full[: re.search(r"\b%s\s*\(" % re.escape(name), full).start()]
        pre = strip_annotations(pre)
        static = bool(re.search(r"\bstatic\b", pre))
        pre = re.sub(r"\b(static|virtual|inline)\b", "", pre).strip()
        params = []
        for p in m.get("inner", []):
            if p.get("kind") != "ParmVarDecl":
                continue
            ptxt = text(p["range"])
            pann = annotations_in(ptxt)
            ptxt = strip_annotations(ptxt)
            # iig passes "T * const name[N]" arrays as "T ** const name"
            ptxt = re.sub(r"^(.*?)\s*\*\s*const\s+(\w+)\s*\[\s*\w+\s*\]$", r"\1 ** const \2", ptxt)
            nodef = ptxt.split("=", 1)[0].strip() if p.get("init") else ptxt
            params.append({"name": p.get("name", ""), "text": ptxt, "nodefault": nodef,
                           "anns": pann})
        qt = m["type"]["qualType"]
        const = qt.rstrip().endswith(" const")
        return Method(name, pre, params, static, m.get("virtual", False),
                      m.get("pure", False), const, override, anns)

    walk(ast, True)
    return classes


def kernel_definitions(dirs):
    """Class::method names the kernel defines (definitions start a line)."""
    defs = set()
    rx = re.compile(r"^([A-Z]\w*)::(~?\w+)\s*\(", re.M)
    for d in dirs:
        for root, _, files in os.walk(d):
            for f in files:
                if f.endswith((".cpp", ".c")) and not f.endswith(".iig.cpp"):
                    try:
                        s = open(os.path.join(root, f), errors="replace").read()
                    except OSError:
                        continue
                    for cls, meth in rx.findall(s):
                        defs.add((cls, meth))
    return defs


# Classes the kernel declares itself (libkern / IOKit headers).
def kernel_declared(c):
    return "native" not in c.anns


LOCAL_ONLY_NAMES = {"init", "free", "retain", "release"}


def is_rpc(m):
    if "localonly" in m.anns:
        return False
    if m.name in LOCAL_ONLY_NAMES:
        return False
    return True


def msgid(cls, meth):
    """A stable 64-bit message ID (FNV-1a of "Class::Method")."""
    h = 0xcbf29ce484222325
    for ch in ("%s::%s" % (cls, meth)).encode():
        h ^= ch
        h = (h * 0x100000001b3) & 0xffffffffffffffff
    return h | 0x8000000000000000


def gen(defn, header, impl, clang, cargs, kdefs, framework, guard_expr=None):
    src = open(defn).read()
    ast = run_clang(defn, clang, cargs)
    allc = collect(ast, src, defn)
    classes = [c for c in allc if c.main]
    byname = {c.name: c for c in allc}
    # EXTENDS(X) classes add their methods to X
    for c in classes:
        if c.extends and c.extends in byname:
            byname[c.extends].methods += [m for m in c.methods if is_rpc(m)]

    def base_method(c, name):
        """The method a class or its bases declare under this name."""
        while c is not None:
            for m in c.methods:
                if m.name == name:
                    yield m
            c = byname.get(c.base)

    def invokereply(c, m):
        return any("invokereply" in x.anns for x in base_method(c, m.name))

    def M(lines):
        return " \\\n".join(lines)

    def cv(m):
        return " const" if m.const else ""

    out = []
    pos = 0
    impl_out = []
    for c in sorted(classes, key=lambda c: c.begin):
        out.append(src[pos:c.begin])
        end = c.end
        if src[end:end + 1] == ";":
            end += 1
        pos = end
        if c.name == "OSMetaClassBase" or c.extends:
            continue
        kd = kernel_declared(c)
        rpc = [m for m in c.methods if is_rpc(m)]
        g = []
        for m in rpc:
            g.append("#define %s_%s_ID 0x%016xULL" % (c.name, m.name, msgid(c.name, m.name)))
            g.append("#define %s_%s_Args %s" % (c.name, m.name, m.param_decl(False) or "void"))
        meth = ["public:"]
        # LOCALONLY helpers of classes the kernel declares (not the usual overrides)
        if kd:
            for m in c.methods:
                if is_rpc(m) or m.override or m.name in LOCAL_ONLY_NAMES:
                    continue
                q = "static " if m.static else ("virtual " if m.virtual else "")
                meth.append("%s%s %s(%s)%s;" % (q, m.ret, m.name, m.param_decl(True), cv(m)))
        for m in rpc:
            plist = m.param_decl(True)
            nodef = m.param_decl(False)
            irp = invokereply(c, m)
            impl_params = ("const IORPC rpc" + (", " + nodef if nodef else "")) if irp else nodef
            if m.static:
                meth.append("static %s %s(%s);" % (m.ret, m.name, plist or "void"))
                meth.append("typedef %s (*%s_Handler)(%s);" % (m.ret, m.name, nodef or "void"))
                meth.append("static %s %s_Impl(%s);" % (m.ret, m.name, impl_params or "void"))
            else:
                extra = (plist + ", " if plist else "") + "OSDispatchMethod supermethod = NULL"
                meth.append("%s %s(%s)%s;" % (m.ret, m.name, extra, cv(m)))
                if "reply" in m.anns:
                    meth.append("kern_return_t %s(const IORPC rpc%s);" % (m.name, (", " + nodef) if nodef else ""))
                meth.append("typedef %s (*%s_Handler)(OSMetaClassBase * target%s);" %
                            (m.ret, m.name, (", " + impl_params) if impl_params else ""))
                meth.append("%s %s_Impl(%s)%s;" % (m.ret, m.name, impl_params, cv(m)))
            if any(a.startswith("type=") for a in m.anns):
                meth.append("kern_return_t CreateAction%s(size_t referenceSize, OSAction ** action);" % m.name)
            meth.append("static kern_return_t %s_Invoke(const IORPC rpc, OSMetaClassBase * target, %s_Handler func);"
                        % (m.name, m.name))
        g.append("#define %s_Methods \\\n%s\n" % (c.name, M(meth)))
        km = ["public:",
              "virtual kern_return_t Dispatch(const IORPC rpc) APPLE_KEXT_OVERRIDE;",
              "static kern_return_t _Dispatch(%s * self, const IORPC rpc);" % c.name]
        g.append("#define %s_KernelMethods \\\n%s\n" % (c.name, M(km)))
        if not kd:
            base = c.base or "OSObject"
            body = ["struct %s_IVars;" % c.name,
                    "class %s : public %s" % (c.name, base), "{",
                    "\tOSDeclareDefaultStructorsWithDispatch(%s);" % c.name,
                    "\ttypedef %s super;" % base,
                    "public:",
                    "\tstruct %s_IVars * ivars;" % c.name]
            for m in c.methods:
                if is_rpc(m):
                    continue
                q = "static " if m.static else ("virtual " if m.virtual else "")
                body.append("\t%s%s %s(%s)%s%s;" % (q, m.ret, m.name, m.param_decl(True), cv(m),
                                                   " APPLE_KEXT_OVERRIDE" if m.override else ""))
            body.append("};")
            g.append("\n".join(body))
        out.append("\n".join(g) + "\n")

        # implementation
        if not kd:
            impl_out.append("OSDefineMetaClassAndStructors(%s, %s);" % (c.name, c.base or "OSObject"))
        if (c.name, "Dispatch") not in kdefs:
            impl_out.append("kern_return_t\n%s::Dispatch(const IORPC rpc)\n{\n\treturn _Dispatch(this, rpc);\n}\n"
                            % c.name)
        if (c.name, "_Dispatch") not in kdefs:
            impl_out.append("kern_return_t\n%s::_Dispatch(%s * self, const IORPC rpc)\n{\n"
                            "\t(void)self; (void)rpc;\n\treturn kIOReturnUnsupported;\n}\n" % (c.name, c.name))
        if (c.name + "::MetaClass", "Dispatch") not in kdefs:
            # class (static) methods would be dispatched here; there are none
            impl_out.append("kern_return_t\n%s::MetaClass::Dispatch(const IORPC rpc)\n{\n"
                            "\treturn OSMetaClassBase::Dispatch(rpc);\n}\n" % c.name)
        # LOCALONLY helpers the header declares for the kernel but only a
        # driver implements: virtual ones need a body for the vtable
        if kd:
            for m in c.methods:
                if is_rpc(m) or m.override or m.name in LOCAL_ONLY_NAMES or m.static:
                    continue
                if not m.virtual or (c.name, m.name) in kdefs:
                    continue
                unused = "".join("\t(void)%s;\n" % p["name"] for p in m.params if p["name"])
                ret = "" if m.ret == "void" else ("\treturn kIOReturnUnsupported;\n"
                                                  if m.ret in ("kern_return_t", "IOReturn") else "\treturn {};\n")
                impl_out.append("%s\n%s::%s(%s)%s\n{\n%s%s}\n" % (
                    m.ret, c.name, m.name, m.param_decl(False), cv(m), unused, ret))
        for m in rpc:
            irp = invokereply(c, m)
            has_impl = (c.name, m.name + "_Impl") in kdefs and not irp
            nodef = m.param_decl(False)
            unused = "".join("\t(void)%s;\n" % p["name"] for p in m.params if p["name"])
            if m.ret == "void":
                unsup = ""
            elif m.ret in ("kern_return_t", "IOReturn"):
                unsup = "\treturn kIOReturnUnsupported;\n"
            else:
                unsup = "\treturn {};\n"
            if (c.name, m.name) not in kdefs:
                call = "%s_Impl(%s)" % (m.name, m.arg_names())
                if m.static:
                    sig = "%s\n%s::%s(%s)" % (m.ret, c.name, m.name, nodef or "void")
                else:
                    sig = "%s\n%s::%s(%sOSDispatchMethod supermethod)%s" % (
                        m.ret, c.name, m.name, (nodef + ", ") if nodef else "", cv(m))
                    unused += "\t(void)supermethod;\n"
                if has_impl:
                    body = ("\t%s;\n" % call) if m.ret == "void" else ("\treturn %s;\n" % call)
                else:
                    body = unused + unsup
                impl_out.append("%s\n{\n%s}\n" % (sig, body))
                if "reply" in m.anns and not m.static:
                    impl_out.append("kern_return_t\n%s::%s(const IORPC rpc%s)\n{\n\t(void)rpc;\n%s\treturn kIOReturnUnsupported;\n}\n"
                                    % (c.name, m.name, (", " + nodef) if nodef else "",
                                       "".join("\t(void)%s;\n" % p["name"] for p in m.params if p["name"])))
            if any(a.startswith("type=") for a in m.anns) and (c.name, "CreateAction" + m.name) not in kdefs:
                impl_out.append("kern_return_t\n%s::CreateAction%s(size_t referenceSize, OSAction ** action)\n{\n"
                                "\treturn OSAction::Create(this, %s_%s_ID, %s_%s_ID, referenceSize, action);\n}\n"
                                % (c.name, m.name, c.name, m.name, c.name, m.name))
            if (c.name, m.name + "_Invoke") not in kdefs:
                impl_out.append("kern_return_t\n%s::%s_Invoke(const IORPC rpc, OSMetaClassBase * target, %s_Handler func)\n{\n"
                                "\t(void)rpc; (void)target; (void)func;\n\treturn kIOReturnUnsupported;\n}\n"
                                % (c.name, m.name, m.name))
    out.append(src[pos:])
    h = "".join(out)
    # .iig includes become the generated headers
    h = re.sub(r"(#include\s*<%s/[^>]+)\.iig>" % framework, r"\1.h>", h)
    # @iig implementation blocks (inside comments) go to the .iig.cpp
    impl_inc = re.findall(r"@iig implementation\n(.*?)@iig end", src, re.S)
    with open(header, "w") as f:
        f.write("/* generated by scripts/iig.py from %s: do not edit */\n" % os.path.basename(defn))
        f.write(h)
        f.write("\n")
    with open(impl, "w") as f:
        f.write("/* generated by scripts/iig.py from %s: do not edit */\n" % os.path.basename(defn))
        if os.path.dirname(os.path.abspath(header)) == os.path.dirname(os.path.abspath(impl)):
            f.write("#include \"%s\"\n" % os.path.basename(header))
        else:
            f.write("#include <%s/%s>\n" % (framework, os.path.basename(header)))
        f.write("#include <IOKit/IOReturn.h>\n")
        f.write("#include <DriverKit/OSAction.h>\n")
        for blk in impl_inc:
            f.write(blk)
        if guard_expr:
            f.write("\n#if %s\n" % guard_expr)
        f.write("\n" + "\n".join(impl_out))
        if guard_expr:
            f.write("\n#endif /* %s */\n" % guard_expr)


def main():
    argv = sys.argv[1:]
    cargs = []
    if "--" in argv:
        i = argv.index("--")
        argv, cargs = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser()
    ap.add_argument("--def", dest="defn", required=True)
    ap.add_argument("--header", required=True)
    ap.add_argument("--impl", required=True)
    ap.add_argument("--framework-name", default="DriverKit")
    ap.add_argument("--impl-guard", default=None,
                    help="#if expression around the generated definitions")
    ap.add_argument("--clang", default=os.environ.get("CLANGXX", "clang++"))
    ap.add_argument("--kernel-src", action="append", default=[])
    a = ap.parse_args(argv)
    gen(a.defn, a.header, a.impl, a.clang, cargs, kernel_definitions(a.kernel_src),
        a.framework_name, a.impl_guard)


if __name__ == "__main__":
    main()
