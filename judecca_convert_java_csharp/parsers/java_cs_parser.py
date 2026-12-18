"""Java & C# -> JIR recursive-descent frontend."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from ..ir import (
    ArrayDecl,
    ArrayLit,
    Assign,
    AugAssign,
    BinOp,
    BoolLit,
    Break,
    Call,
    ConstDecl,
    Continue,
    ConvertOptions,
    DoWhile,
    EnumDef,
    Expr,
    ExprStmt,
    FieldAccess,
    FieldAssign,
    FloatLit,
    FuncDecl,
    If,
    IfExpr,
    Index,
    IndexAssign,
    IntLit,
    Module,
    Param,
    Print,
    Return,
    Stmt,
    StrLit,
    StructDef,
    StructLit,
    Switch,
    UnaryOp,
    Var,
    VarDecl,
    While,
)
from .lexer_base import TokenStream, parse_int_literal, tokenize

_MODIFIERS = frozenset({
    "public", "private", "protected", "internal", "static", "final", "readonly",
    "const", "abstract", "virtual", "override", "sealed", "partial", "async",
    "extern", "unsafe", "volatile", "transient", "synchronized", "native", "strictfp",
    "ref", "out", "in", "params",
})

_PRIM_TYPES = frozenset({
    "void", "bool", "boolean", "byte", "sbyte", "short", "ushort",
    "int", "uint", "long", "ulong", "nint", "nuint", "char",
    "float", "double", "decimal", "string", "String", "object", "Object",
    "var", "dynamic", "Integer", "Long", "Double", "Boolean",
})


class JavaCsParser:
    def __init__(self, source: str, options: ConvertOptions, is_csharp: bool = False):
        self.is_cs = is_csharp
        self.opts = options
        self.mod = Module(source_lang="csharp" if is_csharp else "java", word_width=options.word_width)
        self.ts = TokenStream(tokenize(source))
        self.class_fields: Dict[str, List[str]] = {}
        self.class_methods: Dict[str, set[str]] = {}
        self.static_methods: Dict[str, str] = {}   # method_name -> owning class
        self.var_types: Dict[str, str] = {}
        self.current_class: Optional[str] = None
        self.main_class: Optional[str] = None

    def parse(self) -> Module:
        while not self.ts.eof():
            self._parse_top()
        return self.mod

    def _skip_annotations(self) -> None:
        while True:
            # Java @Annotation(...)
            if self.ts.match("@"):
                if self.ts.cur().kind == "IDENT":
                    self.ts.bump()
                if self.ts.at("("):
                    self.ts.skip_balanced("(", ")")
                continue
            # C# [Attribute(...)]
            if self.is_cs and self.ts.at("["):
                self.ts.skip_balanced("[", "]")
                continue
            break

    def _read_modifiers(self) -> set[str]:
        mods: set[str] = set()
        while self.ts.at_any(_MODIFIERS):
            mods.add(self.ts.bump().text)
        return mods

    def _read_type(self) -> Tuple[str, bool]:
        """Read Java/C# type including generics & array brackets; return (base_type, is_array)."""
        if self.ts.cur().kind != "IDENT":
            return "word", False
        base = self.ts.bump().text
        while self.ts.match(".") and self.ts.cur().kind == "IDENT":
            base = self.ts.bump().text
        if self.ts.at("<"):
            self.ts.skip_generic_args()
        self.ts.match("?")  # C# nullable `int?`
        is_arr = False
        while self.ts.match("["):
            is_arr = True
            while not self.ts.eof() and not self.ts.match("]"):
                self.ts.bump()
        return base, is_arr

    def _parse_top(self) -> None:
        self._skip_annotations()
        if self.ts.match(";"):
            return

        if self.ts.match("package") or self.ts.match("import") or self.ts.match("using"):
            while not self.ts.eof() and not self.ts.match(";"):
                self.ts.bump()
            return

        if self.ts.match("namespace"):
            while not self.ts.eof() and not self.ts.at("{") and not self.ts.at(";"):
                self.ts.bump()
            if self.ts.match(";"):  # C# 10 file-scoped namespace
                return
            if self.ts.match("{"):
                while not self.ts.eof() and not self.ts.at("}"):
                    self._parse_top()
                self.ts.match("}")
            return

        mods = self._read_modifiers()
        if self.ts.at_any(("class", "struct", "record", "interface")):
            self._parse_type_container()
            return
        if self.ts.at("enum"):
            self._parse_enum()
            return

        # C# top-level statements (C# 9+)
        if self.is_cs:
            self.mod.top_stmts.extend(self._parse_stmt())
            return

        self.ts.bump()

    def _parse_enum(self) -> None:
        self.ts.expect("enum")
        ename = self.ts.bump().text if self.ts.cur().kind == "IDENT" else "Enum"
        if self.ts.match(":"):
            self._read_type()
        variants: List[Tuple[str, int]] = []
        if self.ts.match("{"):
            next_val = 0
            while not self.ts.eof() and not self.ts.at("}"):
                if self.ts.cur().kind == "IDENT":
                    vn = self.ts.bump().text
                    if self.ts.match("="):
                        ex = self._expr()
                        if isinstance(ex, IntLit):
                            next_val = ex.value
                    variants.append((vn, next_val))
                    next_val += 1
                    self.ts.match(",")
                else:
                    self.ts.bump()
            self.ts.match("}")
        self.ts.match(";")
        self.mod.enums.append(EnumDef(ename, variants))

    def _parse_type_container(self) -> None:
        kind = self.ts.bump().text  # class | struct | record | interface
        cname = self.ts.bump().text if self.ts.cur().kind == "IDENT" else "Program"
        self.ts.skip_generic_args()
        # C# record primary constructor `record Point(int X, int Y)`
        fields: List[Tuple[str, str]] = []
        if kind == "record" and self.ts.at("("):
            self.ts.bump()
            while not self.ts.eof() and not self.ts.at(")"):
                fty, _ = self._read_type()
                if self.ts.cur().kind == "IDENT":
                    fields.append((self.ts.bump().text, fty))
                if not self.ts.match(","):
                    break
            self.ts.expect(")")

        while not self.ts.eof() and not self.ts.at("{") and not self.ts.at(";"):
            self.ts.bump()
        if self.ts.match(";"):
            if fields:
                self.class_fields[cname] = [f for f, _ in fields]
                self.mod.structs.append(StructDef(cname, fields))
            return

        if kind == "interface":
            self.ts.skip_balanced("{", "}")
            return

        self.class_fields.setdefault(cname, [f for f, _ in fields])
        self.class_methods.setdefault(cname, set())
        prev_cls = self.current_class
        self.current_class = cname
        methods: List[FuncDecl] = []

        self.ts.expect("{")
        while not self.ts.eof() and not self.ts.at("}"):
            self._skip_annotations()
            if self.ts.match(";"):
                continue
            mods = self._read_modifiers()
            if self.ts.at("enum"):
                self._parse_enum()
                continue
            if self.ts.at_any(("class", "struct", "record", "interface")):
                self._parse_type_container()
                continue

            # Constructor: `ClassName(...) { ... }`
            if self.ts.cur().text == cname and self.ts.peek().text == "(":
                self.ts.bump()
                self.ts.skip_balanced("(", ")")
                if self.ts.match(":"):  # C# `: base(...)`
                    while not self.ts.eof() and not self.ts.at("{"):
                        self.ts.bump()
                if self.ts.at("{"):
                    self.ts.skip_balanced("{", "}")
                continue

            # Generic method `<T>` before return type (Java)
            if self.ts.at("<"):
                self.ts.skip_generic_args()

            ty, is_arr = self._read_type()
            if self.ts.cur().kind != "IDENT":
                self.ts.bump()
                continue
            mname = self.ts.bump().text
            self.ts.skip_generic_args()

            if self.ts.at("("):
                is_static = "static" in mods
                fn = self._parse_method(cname, mname, ty, is_static=is_static)
                if fn:
                    methods.append(fn)
            else:
                # Field or C# property
                if "const" in mods or ("static" in mods and "final" in mods):
                    if self.ts.match("="):
                        val = self._expr()
                        self.mod.consts.append(ConstDecl(mname, val))
                    self.ts.match(";")
                else:
                    fields.append((mname, ty))
                    if mname not in self.class_fields[cname]:
                        self.class_fields[cname].append(mname)
                    if self.ts.at("{"):  # C# property `{ get; set; }`
                        self.ts.skip_balanced("{", "}")
                    if self.ts.match("="):
                        self._expr()
                    self.ts.match(";")
        self.ts.match("}")
        self.current_class = prev_cls

        if fields:
            self.mod.structs.append(StructDef(cname, fields))
        self.mod.functions.extend(methods)

    def _parse_method(self, cname: str, mname: str, ret_ty: str, is_static: bool) -> Optional[FuncDecl]:
        prev_vt = self.var_types
        self.var_types = {}
        params: List[Param] = []
        if not is_static:
            params.append(Param("self", cname))
            self.var_types["self"] = cname
            self.class_methods[cname].add(mname)
        else:
            self.static_methods[mname] = cname

        self.ts.expect("(")
        while not self.ts.eof() and not self.ts.at(")"):
            self._skip_annotations()
            self._read_modifiers()
            pty, _ = self._read_type()
            self.ts.match("...")  # Java varargs
            if self.ts.cur().kind == "IDENT":
                pname = self.ts.bump().text
                while self.ts.match("["):
                    self.ts.match("]")
                if self.ts.match("="):
                    self._expr()
                self.var_types[pname] = pty
                params.append(Param(pname, pty if pty in self.class_fields else "word"))
            if not self.ts.match(","):
                break
        self.ts.expect(")")

        # Java `throws Exception`
        if self.ts.match("throws"):
            while not self.ts.eof() and not self.ts.at("{") and not self.ts.at(";"):
                self.ts.bump()

        if self.ts.match(";"):
            self.var_types = prev_vt
            return None

        # C# expression-bodied method `=> expr;`
        if self.ts.match("=>"):
            ex = self._expr()
            self.ts.match(";")
            body: List[Stmt] = [Return(ex)]
        else:
            body = self._parse_block()

        self.var_types = prev_vt
        is_main = mname in ("main", "Main") and is_static
        if is_main:
            self.main_class = cname
            out_name = "main"
        elif is_static:
            out_name = mname
        else:
            out_name = f"{cname}_{mname}"
        return FuncDecl(name=out_name, params=params, return_type="word", body=body, is_void=(ret_ty == "void"))

    def _parse_block(self) -> List[Stmt]:
        stmts: List[Stmt] = []
        if not self.ts.match("{"):
            return self._parse_stmt()
        while not self.ts.eof() and not self.ts.at("}"):
            stmts.extend(self._parse_stmt())
        self.ts.match("}")
        return stmts

    def _is_local_decl(self) -> bool:
        t = self.ts.cur()
        if t.text in ("final", "const"):
            return True
        if t.kind != "IDENT":
            return False
        if t.text in _PRIM_TYPES or t.text in self.class_fields:
            nxt = self.ts.peek()
            # `int x`, `int[] x`, `Point p`, `var x` — NOT `String.format(...)`
            return nxt.kind == "IDENT" or nxt.text in ("[", "<", "?")
        return False

    def _parse_stmt(self) -> List[Stmt]:
        if self.ts.match(";"):
            return []
        if self.ts.at("{"):
            return self._parse_block()

        if self.ts.match("return"):
            if self.ts.match(";"):
                return [Return(IntLit(0))]
            ex = self._expr()
            self.ts.match(";")
            return [Return(ex)]

        if self.ts.match("break"):
            self.ts.match(";")
            return [Break()]

        if self.ts.match("continue"):
            self.ts.match(";")
            return [Continue()]

        if self.ts.match("if"):
            return [self._parse_if()]

        if self.ts.match("while"):
            self.ts.expect("(")
            cond = self._expr()
            self.ts.expect(")")
            return [While(cond=cond, body=self._parse_block())]

        if self.ts.match("do"):
            body = self._parse_block()
            self.ts.expect("while")
            self.ts.expect("(")
            cond = self._expr()
            self.ts.expect(")")
            self.ts.match(";")
            return [DoWhile(body=body, cond=cond)]

        if self.ts.match("for"):
            return self._parse_for()

        if self.ts.match("switch"):
            return [self._parse_switch()]

        if self._is_local_decl():
            return self._parse_local_decl()

        stmts = self._parse_expr_or_assign()
        self.ts.match(";")
        return stmts

    def _parse_if(self) -> If:
        self.ts.expect("(")
        cond = self._expr()
        self.ts.expect(")")
        then_b = self._parse_block()
        elifs: List[Tuple[Expr, List[Stmt]]] = []
        else_b: List[Stmt] = []
        while self.ts.match("else"):
            if self.ts.match("if"):
                self.ts.expect("(")
                ec = self._expr()
                self.ts.expect(")")
                eb = self._parse_block()
                elifs.append((ec, eb))
            else:
                else_b = self._parse_block()
                break
        return If(cond=cond, then_body=then_b, elifs=elifs, else_body=else_b)

    def _parse_for(self) -> List[Stmt]:
        self.ts.expect("(")
        init_s: List[Stmt] = []
        if not self.ts.at(";"):
            if self._is_local_decl():
                init_s = self._parse_local_decl(expect_semi=False)
            else:
                init_s = self._parse_expr_or_assign()
        self.ts.match(";")
        cond: Expr = BoolLit(True)
        if not self.ts.at(";"):
            cond = self._expr()
        self.ts.match(";")
        step_s: List[Stmt] = []
        if not self.ts.at(")"):
            step_s = self._parse_expr_or_assign()
            while self.ts.match(","):
                step_s.extend(self._parse_expr_or_assign())
        self.ts.expect(")")
        body = self._parse_block()
        return init_s + [While(cond=cond, body=body, step=step_s)]

    def _parse_switch(self) -> Switch:
        self.ts.expect("(")
        expr = self._expr()
        self.ts.expect(")")
        cases: List[Tuple[List[Expr], List[Stmt]]] = []
        default_b: List[Stmt] = []
        self.ts.expect("{")
        while not self.ts.eof() and not self.ts.at("}"):
            if self.ts.match("case"):
                vals = [self._expr()]
                self.ts.expect(":")
                while self.ts.match("case"):
                    vals.append(self._expr())
                    self.ts.expect(":")
                body: List[Stmt] = []
                while not self.ts.eof() and not self.ts.at_any(("case", "default", "}")):
                    body.extend(self._parse_stmt())
                cases.append((vals, body))
            elif self.ts.match("default"):
                self.ts.expect(":")
                while not self.ts.eof() and not self.ts.at_any(("case", "default", "}")):
                    default_b.extend(self._parse_stmt())
            else:
                self.ts.bump()
        self.ts.match("}")
        return Switch(expr=expr, cases=cases, default_body=default_b)

    def _parse_local_decl(self, expect_semi: bool = True) -> List[Stmt]:
        mods = self._read_modifiers()
        ty, is_arr = self._read_type()
        out: List[Stmt] = []
        while not self.ts.eof():
            if self.ts.cur().kind != "IDENT":
                break
            name = self.ts.bump().text
            while self.ts.match("["):
                is_arr = True
                self.ts.match("]")
            self.var_types[name] = ty
            if self.ts.match("="):
                if self.ts.at("{"):
                    elems = self._parse_brace_array()
                    out.append(ArrayDecl(name, elems, len(elems)))
                else:
                    init = self._expr()
                    if isinstance(init, StructLit):
                        self.var_types[name] = init.struct_name
                    if isinstance(init, ArrayLit):
                        out.append(ArrayDecl(name, init.elements, len(init.elements)))
                    else:
                        out.append(VarDecl(name, init, mutable=("const" not in mods and "final" not in mods)))
            else:
                out.append(VarDecl(name, IntLit(0), mutable=True))
            if not self.ts.match(","):
                break
        if expect_semi:
            self.ts.match(";")
        return out

    def _parse_brace_array(self) -> List[Expr]:
        elems: List[Expr] = []
        self.ts.expect("{")
        while not self.ts.eof() and not self.ts.at("}"):
            elems.append(self._expr())
            if not self.ts.match(","):
                break
        self.ts.match("}")
        return elems

    def _parse_expr_or_assign(self) -> List[Stmt]:
        if self.ts.at_any(("++", "--")):
            op = "+" if self.ts.bump().text == "++" else "-"
            if self.ts.cur().kind == "IDENT":
                return [AugAssign(self.ts.bump().text, op, IntLit(1))]

        lhs = self._expr()

        if self.ts.at_any(("++", "--")):
            op = "+" if self.ts.bump().text == "++" else "-"
            if isinstance(lhs, Var):
                return [AugAssign(lhs.name, op, IntLit(1))]

        if self.ts.match("="):
            rhs = self._expr()
            if isinstance(lhs, Var):
                return [Assign(lhs.name, rhs)]
            if isinstance(lhs, Index) and isinstance(lhs.target, Var):
                return [IndexAssign(lhs.target.name, lhs.index, rhs)]
            if isinstance(lhs, FieldAccess) and isinstance(lhs.target, Var):
                return [FieldAssign(lhs.target.name, lhs.field_name, rhs)]
            return [ExprStmt(rhs)]

        aug_ops = {
            "+=": "+", "-=": "-", "*=": "*", "/=": "/", "%=": "%",
            "&=": "&", "|=": "|", "^=": "^", "<<=": "<<", ">>=": ">>",
        }
        if self.ts.cur().text in aug_ops:
            op = aug_ops[self.ts.bump().text]
            rhs = self._expr()
            if isinstance(lhs, Var):
                return [AugAssign(lhs.name, op, rhs)]
            if isinstance(lhs, Index) and isinstance(lhs.target, Var):
                return [IndexAssign(lhs.target.name, lhs.index, BinOp(op, lhs, rhs))]
            if isinstance(lhs, FieldAccess) and isinstance(lhs.target, Var):
                return [FieldAssign(lhs.target.name, lhs.field_name, BinOp(op, lhs, rhs))]
            return []

        if isinstance(lhs, Call) and lhs.callee == "_jvm_print":
            return [Print(a) for a in lhs.args] if lhs.args else [Print(IntLit(0))]

        return [ExprStmt(lhs)]

    # --- Expressions ---

    def _expr(self) -> Expr:
        return self._ternary()

    def _ternary(self) -> Expr:
        c = self._logor()
        if self.ts.match("?"):
            t = self._expr()
            self.ts.expect(":")
            e = self._ternary()
            return IfExpr(c, t, e)
        return c

    def _logor(self) -> Expr:
        left = self._logand()
        while self.ts.match("||"):
            left = BinOp("||", left, self._logand())
        return left

    def _logand(self) -> Expr:
        left = self._bitor()
        while self.ts.match("&&"):
            left = BinOp("&&", left, self._bitor())
        return left

    def _bitor(self) -> Expr:
        left = self._bitxor()
        while self.ts.match("|"):
            left = BinOp("|", left, self._bitxor())
        return left

    def _bitxor(self) -> Expr:
        left = self._bitand()
        while self.ts.match("^"):
            left = BinOp("^", left, self._bitand())
        return left

    def _bitand(self) -> Expr:
        left = self._equality()
        while self.ts.match("&"):
            left = BinOp("&", left, self._equality())
        return left

    def _equality(self) -> Expr:
        left = self._relational()
        while self.ts.at_any(("==", "!=")):
            op = self.ts.bump().text
            left = BinOp(op, left, self._relational())
        return left

    def _relational(self) -> Expr:
        left = self._shift()
        while self.ts.at_any(("<", "<=", ">", ">=")):
            op = self.ts.bump().text
            left = BinOp(op, left, self._shift())
        return left

    def _shift(self) -> Expr:
        left = self._additive()
        while self.ts.at_any(("<<", ">>", ">>>")):
            op = self.ts.bump().text
            if op == ">>>":
                op = ">>"
            left = BinOp(op, left, self._additive())
        return left

    def _additive(self) -> Expr:
        left = self._multiplicative()
        while self.ts.at_any(("+", "-")):
            op = self.ts.bump().text
            left = BinOp(op, left, self._multiplicative())
        return left

    def _multiplicative(self) -> Expr:
        left = self._unary()
        while self.ts.at_any(("*", "/", "%")):
            op = self.ts.bump().text
            left = BinOp(op, left, self._unary())
        return left

    def _unary(self) -> Expr:
        if self.ts.match("!"):
            return UnaryOp("!", self._unary())
        if self.ts.match("-"):
            return UnaryOp("-", self._unary())
        if self.ts.match("+"):
            return UnaryOp("+", self._unary())
        if self.ts.match("~"):
            return UnaryOp("~", self._unary())
        if self.ts.match("new"):
            ty, _ = self._read_type()
            # `new int[] { 1, 2, 3 }` or `new int[5]`
            if self.ts.at("{"):
                return ArrayLit(self._parse_brace_array())
            if self.ts.at("["):
                self.ts.bump()
                sz = self._expr() if not self.ts.at("]") else IntLit(4)
                self.ts.expect("]")
                if self.ts.at("{"):
                    return ArrayLit(self._parse_brace_array())
                n = sz.value if isinstance(sz, IntLit) else 4
                return ArrayLit([IntLit(0)] * max(1, min(n, 32)))
            args = self._call_args() if self.ts.match("(") else []
            fnames = self.class_fields.get(ty, [])
            pairs = [(fnames[i], args[i]) for i in range(min(len(fnames), len(args)))]
            return StructLit(ty, pairs)
        # Java/C# cast `(int)x`
        if self.ts.at("(") and self.ts.peek().text in _PRIM_TYPES and self.ts.peek(2).text == ")":
            self.ts.bump()
            self.ts.bump()
            self.ts.bump()
            return self._unary()
        return self._postfix()

    def _postfix(self) -> Expr:
        expr = self._primary()
        while not self.ts.eof():
            if self.ts.match("["):
                idx = self._expr()
                self.ts.expect("]")
                expr = Index(expr, idx)
            elif self.ts.match("."):
                if self.ts.cur().kind == "IDENT":
                    fld = self.ts.bump().text
                    if self.ts.match("("):
                        args = self._call_args()
                        expr = self._resolve_method(expr, fld, args)
                    else:
                        if fld in ("length", "Length", "Count"):
                            expr = Call("_builtin_len", [expr])
                        else:
                            expr = FieldAccess(expr, fld)
            elif self.ts.match("("):
                args = self._call_args()
                if isinstance(expr, Var):
                    expr = Call(expr.name, args)
            else:
                break
        return expr

    def _resolve_method(self, obj: Expr, method: str, args: List[Expr]) -> Expr:
        # System.out.println / Console.WriteLine
        if isinstance(obj, FieldAccess) and isinstance(obj.target, Var) and obj.target.name == "System" and obj.field_name == "out":
            if method in ("println", "print", "printf"):
                if method == "printf" and len(args) >= 2 and isinstance(args[0], StrLit):
                    args = args[1:]
                return Call("_jvm_print", args)
        if isinstance(obj, Var):
            if obj.name == "Console" and method in ("WriteLine", "Write"):
                return Call("_jvm_print", args)
            if obj.name == "Math":
                mmap = {
                    "abs": "_builtin_abs", "Abs": "_builtin_abs",
                    "min": "_builtin_min", "Min": "_builtin_min",
                    "max": "_builtin_max", "Max": "_builtin_max",
                    "pow": "_builtin_pow", "Pow": "_builtin_pow",
                    "sqrt": "_builtin_sqrt", "Sqrt": "_builtin_sqrt",
                }
                if method in mmap:
                    return Call(mmap[method], args)
            # Static call on class: ClassName.helper(...)
            if obj.name in self.class_fields:
                return Call(method, args)
            # Instance method call
            ty = self.var_types.get(obj.name)
            if ty and method in self.class_methods.get(ty, set()):
                return Call(f"{ty}_{method}", [obj] + args)
        return Call(method, args)

    def _call_args(self) -> List[Expr]:
        args: List[Expr] = []
        while not self.ts.eof() and not self.ts.at(")"):
            args.append(self._expr())
            if not self.ts.match(","):
                break
        self.ts.expect(")")
        return args

    def _primary(self) -> Expr:
        t = self.ts.cur()
        if t.kind == "INT":
            self.ts.bump()
            v, is_hex = parse_int_literal(t.text)
            return IntLit(v, hex_hint=is_hex)
        if t.kind == "FLOAT":
            self.ts.bump()
            return FloatLit(float(t.text.replace("_", "")))
        if t.kind == "STR":
            self.ts.bump()
            return StrLit(t.text)
        if t.kind == "CHAR":
            self.ts.bump()
            return IntLit(ord(t.text) if t.text else 0)
        if t.text == "true":
            self.ts.bump()
            return BoolLit(True)
        if t.text == "false":
            self.ts.bump()
            return BoolLit(False)
        if t.text == "null":
            self.ts.bump()
            return IntLit(0)
        if t.text == "this":
            self.ts.bump()
            return Var("self")
        if t.text == "(":
            self.ts.bump()
            ex = self._expr()
            self.ts.expect(")")
            return ex
        if t.kind == "IDENT":
            name = self.ts.bump().text
            if self.current_class and name not in self.var_types and name in self.class_fields.get(self.current_class, []):
                return FieldAccess(Var("self"), name)
            return Var(name)

        self.ts.bump()
        return IntLit(0)


def parse_java(source: str, options: ConvertOptions) -> Module:
    """Parse Java source into JIR."""
    return JavaCsParser(source, options, is_csharp=False).parse()


def parse_csharp(source: str, options: ConvertOptions) -> Module:
    """Parse C# source into JIR."""
    return JavaCsParser(source, options, is_csharp=True).parse()
