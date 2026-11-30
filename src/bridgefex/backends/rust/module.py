# SPDX-License-Identifier: Apache-2.0
"""The files of the Rust crate: the declarations of the C functions, and a module for each
header with its classes and functions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ...errors import Diagnostic, GenerationError
from ...model import EnumRef, ScalarType, StructRef
from ...naming import unique_name
from ...plan import (
    CallableKind,
    CallablePlan,
    CFunction,
    ClassPlan,
    EnumPlan,
    FfiKind,
    FunctionPlan,
    HeaderPlan,
    ModulePlan,
    StructPlan,
)
from . import directors
from .lower import Names, Sinks, lower_callable
from .mapping import Unsupported, native_type, restype, scalar
from .naming import identifier, snake, type_name, upper_snake
from .source import Source


def header_module(header: HeaderPlan) -> str:
    """The name of the module of a header."""
    return identifier(snake(header.stem))


def class_module(cls: ClassPlan | StructPlan) -> str:
    """The module that holds the enums that a class or a struct declares."""
    return identifier(snake(cls.model.name))


def build_names(plan: ModulePlan) -> Names:
    classes: dict[str, str] = {}
    enums: dict[str, str] = {}
    structs: dict[str, str] = {}
    enum_plans: dict[str, EnumPlan] = {}
    struct_plans: dict[str, StructPlan] = {}
    errors: list[Diagnostic] = []
    classes_by_header: dict[str, dict[str, str]] = {}
    for header in plan.headers:
        prefix = f"crate::{header_module(header)}"
        taken: dict[str, str] = {}
        classes_by_header[header.stem] = taken
        modules: dict[str, str] = {}

        def claim(
            name: str,
            what: str,
            location: object,
            header: HeaderPlan = header,
            taken: dict[str, str] = taken,
        ) -> None:
            if name in taken:
                errors.append(
                    Diagnostic(
                        f"'{what}' and '{taken[name]}' get the Rust name '{name}' in "
                        f"{header.stem}.h",
                        location,  # type: ignore[arg-type]
                    )
                )
            taken[name] = what

        def nested(
            owner: ClassPlan | StructPlan,
            prefix: str = prefix,
            modules: dict[str, str] = modules,
        ) -> None:
            if not owner.enums:
                return
            module = class_module(owner)
            other = modules.setdefault(module, owner.model.qualified_name)
            if other != owner.model.qualified_name:
                errors.append(
                    Diagnostic(
                        f"'{owner.model.qualified_name}' and '{other}' get the Rust module "
                        f"'{module}' for their enums",
                        owner.model.location,
                    )
                )
            for item in owner.enums:
                enums[item.c_type] = f"{prefix}::{module}::{type_name(item.model.name)}"
                enum_plans[item.model.usr] = item

        for item in header.items:
            if isinstance(item, ClassPlan | EnumPlan | StructPlan):
                claim(type_name(item.model.name), item.model.qualified_name, item.model.location)
            if isinstance(item, ClassPlan):
                classes[item.c_type] = f"{prefix}::{type_name(item.model.name)}"
                nested(item)
            elif isinstance(item, EnumPlan):
                enums[item.c_type] = f"{prefix}::{type_name(item.model.name)}"
                enum_plans[item.model.usr] = item
            elif isinstance(item, StructPlan):
                structs[item.c_type] = f"{prefix}::{type_name(item.model.name)}"
                struct_plans[item.model.usr] = item
                nested(item)
    found: dict[str, directors.DirectorNames] = {}
    native_types: dict[str, str] = {}
    for header in plan.headers:
        claimed = {name for name in classes_by_header[header.stem]}
        for item in header.items:
            if not isinstance(item, ClassPlan) or item.director is None:
                continue
            derivable = directors.build(item, claimed)
            if derivable is None:
                continue
            found[item.c_type] = derivable
            native_types[item.director.director_type] = derivable.native
            native_types[item.director.vtable_type] = derivable.vtable
    if errors:
        raise GenerationError(errors)
    sinks = (
        Sinks(
            plan.string_sink_type,
            plan.vector_sink_type,
            plan.string_sink_set,
            plan.vector_sink_set,
            plan.vector_sink_set_strings,
        )
        if found
        else Sinks()
    )
    return Names(
        classes,
        enums,
        structs,
        enum_plans,
        struct_plans,
        directors=found,
        sinks=sinks,
        has_directors=bool(found),
        native_types=native_types,
    )


# native.rs -----------------------------------------------------------------------------------


def _problem(error: Unsupported) -> Diagnostic:
    return Diagnostic(f"Rust: {error}", error.location)


def native_source(plan: ModulePlan, names: Names, problems: list[Diagnostic]) -> str:
    """``problems`` gets what the crate cannot declare (it goes on, to report all of it)."""
    handles = names.types
    enums = names.raw_enums
    src = Source()
    src.line("// Generated by bridgefex. Do not edit.")
    src.line("//! The declarations of the functions of the C API.")
    src.line("#![allow(non_snake_case, dead_code)]")
    src.line()
    src.open('extern "C"')
    src.line(f"pub(crate) fn {plan.last_error}() -> *const ::core::ffi::c_char;")
    src.line(f"pub(crate) fn {plan.api_fingerprint_function}() -> *const ::core::ffi::c_char;")
    src.line(f"pub(crate) fn {plan.free_function}(memory: *mut ::core::ffi::c_void);")
    functions: list[CFunction] = []
    for header in plan.headers:
        functions.extend(header.c_functions)
        # What a derived class needs: the functions that make a director and run the class.
        functions.extend(
            function
            for director in header.directors
            if director.c_type in names.directors
            for function in director.functions
        )
    for function in functions:
        try:
            _declare(src, function, handles, enums)
        except Unsupported as error:
            problems.append(_problem(error))
    src.close()
    if names.directors:
        src.line()
        directors.sink_declarations(src, names)
        for header in plan.headers:
            for item in header.items:
                if isinstance(item, ClassPlan) and item.c_type in names.directors:
                    directors.native_declarations(src, plan, item, names)
    return src.text()


def _declare(
    src: Source, function: CFunction, handles: dict[str, str], enums: dict[str, str]
) -> None:
    try:
        parameters = ", ".join(
            f"{identifier(param.name)}: {native_type(param, handles, enums)}"
            for param in function.params
        )
        returns = restype(function, handles)
    except Unsupported as error:
        raise Unsupported(f"'{function.description}': {error}", function.location) from error
    src.line(f"pub(crate) fn {function.name}({parameters}){returns};")


# One module per header -----------------------------------------------------------------------


def header_source(
    plan: ModulePlan, header: HeaderPlan, names: Names, problems: list[Diagnostic]
) -> str:
    """The module of a header. A function that the bindings cannot wrap yet is left out and goes
    to ``problems`` (the generation fails, and says all of them)."""
    src = Source()
    src.line(f'// Generated by bridgefex from "{header.stem}.h". Do not edit.')
    functions: list[FunctionPlan] = []
    for item in header.items:
        if isinstance(item, ClassPlan):
            src.line()
            _class(src, plan, item, names, problems)
        elif isinstance(item, FunctionPlan):
            functions.append(item)
        elif isinstance(item, EnumPlan):
            src.line()
            _enum(src, item)
        else:
            src.line()
            _struct(src, item, names)
    taken: dict[str, str] = {}
    for item in functions:
        src.line()
        _guarded(problems, _function, src, plan, item.callable, names, taken, declaring=None)
    return src.text()


def _guarded(
    problems: list[Diagnostic], function: Callable[..., None], *args: object, **kwargs: object
) -> None:
    try:
        function(*args, **kwargs)
    except Unsupported as error:
        problems.append(_problem(error))


def callable_name(
    call: CallablePlan, constructors: int = 0, reserved: frozenset[str] = frozenset()
) -> str:
    """The Rust name of a function, method or constructor: the C++ name in snake case and the
    overload suffix of the C API; a constructor is ``new`` (and its suffix, if the class has
    several). A method that has the name of one that the bindings add to the class (``reserved``:
    ``as_<base>``, ``into_base``) gets a trailing underscore, as a keyword does."""
    suffix = snake(call.suffix) if call.suffix else ""
    if call.kind is CallableKind.CONSTRUCTOR:
        return identifier("new" + ("" if constructors == 1 else suffix))
    if call.kind is CallableKind.DIRECTOR_CONSTRUCTOR:
        return identifier("derive" + ("" if constructors == 1 else suffix))
    name = identifier(snake(call.name) + suffix)
    return f"{name}_" if name in reserved else name


def generated_names(cls: ClassPlan) -> frozenset[str]:
    """The methods that the bindings add to a class (and to its ``Owned``) for its base classes:
    a method of the header cannot have these names, or it would hide them (or be hidden)."""
    views = {view.c_type for view in cls.views}
    names: set[str] = set()
    if cls.director is not None and directors.overridable(cls):
        count = len(cls.director.constructors)
        names.update(callable_name(ctor, count) for ctor in cls.director.constructors)
    for position, base in enumerate(cls.bases):
        if base.c_type not in views:
            continue
        word = snake(base.model.name)
        if position:
            names.update((f"as_{word}", f"as_{word}_mut"))
        if base.model.virtual_destructor:
            names.add(into_name(position, word))
    return frozenset(names)


def into_name(position: int, word: str) -> str:
    """The method of ``Owned`` that gives the object as a base class: ``into_base`` for the
    first, ``into_<base>`` for the others (a base that is called ``Base`` is not the first)."""
    if position == 0:
        return "into_base"
    return "into_base_" if word == "base" else f"into_{word}"


@dataclass(frozen=True, slots=True)
class Target:
    """Where a function of the C API is in the crate, for what calls the crate by name (the
    runner of the conformance scenarios)."""

    call: CallablePlan
    path: str
    """For a free function, a static method or a constructor: its path from the root of the
    crate; for a method: its name."""

    class_type: str | None = None
    """The C type of the class that the function belongs to."""


def targets(plan: ModulePlan) -> dict[str, Target]:
    """Every function of the C API that the crate wraps, by the name of its C function."""
    found: dict[str, Target] = {}
    for header in plan.headers:
        module = f"{plan.name}::{header_module(header)}"
        for item in header.items:
            if isinstance(item, FunctionPlan):
                call = item.callable
                found[call.function.name] = Target(call, f"{module}::{callable_name(call)}")
            elif isinstance(item, ClassPlan):
                owner = f"{module}::{type_name(item.model.name)}"
                for ctor in item.constructors:
                    name = callable_name(ctor, len(item.constructors))
                    found[ctor.function.name] = Target(ctor, f"{owner}::{name}", item.c_type)
                reserved = generated_names(item)
                for member in item.members:
                    name = callable_name(member, reserved=reserved)
                    static = member.kind is CallableKind.STATIC
                    found[member.function.name] = Target(
                        member, f"{owner}::{name}" if static else name, item.c_type
                    )
    return found


def _class(
    src: Source, plan: ModulePlan, cls: ClassPlan, names: Names, problems: list[Diagnostic]
) -> None:
    name = type_name(cls.model.name)
    src.doc(cls.model.qualified_name)
    src.line("#[repr(C)]")
    src.open(f"pub struct {name}")
    src.line("_data: [u8; 0],")
    src.line("_marker: ::core::marker::PhantomData<(*mut u8, ::core::marker::PhantomPinned)>,")
    src.close()
    src.line()
    src.line(f"impl crate::runtime::sealed::Sealed for {name} {{}}")
    src.line()
    # No state to show (the object is C++'s), but `Owned<Name>` and what holds one can be `Debug`.
    src.open(f"impl ::core::fmt::Debug for {name}")
    src.open("fn fmt(&self, f: &mut ::core::fmt::Formatter<'_>) -> ::core::fmt::Result")
    src.line(f'f.debug_struct("{name}").finish_non_exhaustive()')
    src.close()
    src.close()
    src.line()
    src.open(f"impl crate::runtime::Class for {name}")
    src.open(f"unsafe fn destroy(object: *mut {name})")
    src.line(f"unsafe {{ crate::native::{cls.destroy.name}(object) }}")
    src.close()
    src.close()
    src.line()
    src.open(f"impl {name}")
    taken: dict[str, str] = {}
    first = True
    for ctor in cls.constructors:
        if not first:
            src.line()
        first = False
        _guarded(
            problems,
            _function,
            src,
            plan,
            ctor,
            names,
            taken,
            declaring=cls,
            called=callable_name(ctor, len(cls.constructors)),
        )
    reserved = generated_names(cls)
    for member in cls.members:
        if not first:
            src.line()
        first = False
        _guarded(
            problems,
            _function,
            src,
            plan,
            member,
            names,
            taken,
            declaring=cls,
            called=callable_name(member, reserved=reserved),
        )
    src.close()
    _inheritance(src, plan, cls, names)
    _nested(src, cls)
    _director(src, plan, cls, names, taken=taken, problems=problems)


def _director(
    src: Source,
    plan: ModulePlan,
    cls: ClassPlan,
    names: Names,
    *,
    taken: dict[str, str],
    problems: list[Diagnostic],
) -> None:
    """What a class that Rust can derive from has besides its own functions: the trait that a
    value implements to override its virtual methods, the object that an override runs on, and the
    functions that make an object of the class that runs them."""
    derivable = names.directors.get(cls.c_type)
    if derivable is None or cls.director is None:
        return
    src.line()
    directors.trait_source(src, cls, derivable, names)
    src.line()
    directors.base_source(src, plan, cls, derivable, names)
    src.line()
    src.open(f"impl {type_name(cls.model.name)}")
    directors.vtable_source(src, cls, derivable, names)
    count = len(cls.director.constructors)
    for ctor in cls.director.constructors:
        src.line()
        _guarded(
            problems,
            _function,
            src,
            plan,
            ctor,
            names,
            taken,
            declaring=cls,
            called=callable_name(ctor, count),
        )
    src.close()


def _inheritance(src: Source, plan: ModulePlan, cls: ClassPlan, names: Names) -> None:
    """The class derefs to its first base class (so the methods of the base are its own, and a
    reference to the class goes where a reference to the base is expected); the other bases are
    reached with ``as_<base>``. The pointer to a base is not always the pointer to the object, so
    the conversions are those of the C API."""
    name = type_name(cls.model.name)
    by_view = {view.c_type: view for view in cls.views}
    for position, base in enumerate(cls.bases):
        view = by_view.get(base.c_type)
        if view is None:
            continue
        base_path = names.classes[base.c_type]
        if position == 0:
            src.line()
            src.open(f"impl ::core::ops::Deref for {name}")
            src.line(f"type Target = {base_path};")
            src.line()
            src.open(f"fn deref(&self) -> &{base_path}")
            src.line(f"unsafe {{ &*crate::native::{view.const_upcast.name}(self) }}")
            src.close()
            src.close()
            src.line()
            src.open(f"impl ::core::ops::DerefMut for {name}")
            src.open(f"fn deref_mut(&mut self) -> &mut {base_path}")
            src.line(f"unsafe {{ &mut *crate::native::{view.upcast.name}(self) }}")
            src.close()
            src.close()
        else:
            word = snake(base.model.name)
            src.line()
            src.open(f"impl {name}")
            src.prose(f"This object as a `{base.model.qualified_name}`, which is part of it.")
            src.open(f"pub fn as_{word}(&self) -> &{base_path}")
            src.line(f"unsafe {{ &*crate::native::{view.const_upcast.name}(self) }}")
            src.close()
            src.line()
            src.prose(f"This object as a `{base.model.qualified_name}`, which is part of it.")
            src.open(f"pub fn as_{word}_mut(&mut self) -> &mut {base_path}")
            src.line(f"unsafe {{ &mut *crate::native::{view.upcast.name}(self) }}")
            src.close()
            src.close()
        if base.model.virtual_destructor:
            # C++ destroys the object through the base class: it can be owned as one.
            src.line()
            src.open(f"impl crate::Owned<{name}>")
            src.prose(f"This object, owned as a `{base.model.qualified_name}`.")
            word = into_name(position, snake(base.model.name))
            src.open(f"pub fn {word}(self) -> crate::Owned<{base_path}>")
            src.line("let object = crate::Owned::into_raw(self);")
            src.line(f"let base = unsafe {{ crate::native::{view.upcast.name}(object) }};")
            src.line(
                'unsafe { crate::Owned::from_raw(base) }.expect("a base of an object is not NULL")'
            )
            src.close()
            src.close()


def _nested(src: Source, owner: ClassPlan | StructPlan) -> None:
    """The enums declared inside a class or a struct, in a module that has its name."""
    if not owner.enums:
        return
    src.line()
    src.prose(f"The enums that `{owner.model.qualified_name}` declares.")
    src.open(f"pub mod {class_module(owner)}")
    for position, enum in enumerate(owner.enums):
        if position:
            src.line()
        _enum(src, enum)
    src.close()


def _enum(src: Source, enum: EnumPlan) -> None:
    """An enum is a type that holds the integer: C++ may give a value that no enumerator has (a
    flag, a value of the range of an enum without a fixed type), which an ``enum`` of Rust cannot
    hold."""
    name = type_name(enum.model.name)
    raw = scalar(enum.model.underlying.c_name)
    src.doc(enum.comment)
    src.line("#[repr(transparent)]")
    src.line("#[derive(Clone, Copy, PartialEq, Eq, Hash)]")
    src.line(f"pub struct {name}(pub {raw});")
    src.line()
    src.open(f"impl {name}")
    constants: dict[str, str] = {}
    for item in enum.enumerators:
        constant = upper_snake(item.model_name)
        if constant in constants:
            raise GenerationError(
                [
                    Diagnostic(
                        f"the enumerators '{constants[constant]}' and '{item.model_name}' of "
                        f"'{enum.model.qualified_name}' get the Rust name '{constant}'",
                        enum.model.location,
                    )
                ]
            )
        constants[constant] = item.model_name
        src.line(f"pub const {constant}: {name} = {name}({item.value});")
    src.close()
    src.line()
    src.open(f"impl ::core::fmt::Debug for {name}")
    src.open("fn fmt(&self, f: &mut ::core::fmt::Formatter<'_>) -> ::core::fmt::Result")
    src.open("match self.0")
    seen: set[int] = set()
    for item in enum.enumerators:
        if item.value in seen:
            continue  # an alias: the first enumerator with the value names it
        seen.add(item.value)
        src.line(f'{item.value} => f.write_str("{name}::{upper_snake(item.model_name)}"),')
    src.line(f'other => write!(f, "{name}({{}})", other),')
    src.close()
    src.close()
    src.close()


def _struct(src: Source, struct: StructPlan, names: Names) -> None:
    """A value struct is the mirror of the C struct: it crosses the boundary as it is."""
    name = type_name(struct.model.name)
    src.doc(struct.model.qualified_name)
    src.line("#[repr(C)]")
    src.line("#[derive(Clone, Copy, Debug, PartialEq)]")
    src.open(f"pub struct {name}")
    for member, field_name in zip(struct.fields, field_names(struct), strict=True):
        model = member.model
        type_ = _field_type(model.type, names)
        if model.length is not None:
            type_ = f"[{type_}; {model.length}]"
        src.line(f"pub {field_name}: {type_},")
    src.close()
    src.line()
    src.open(f"impl {name}")
    src.prose(f"The value of a default-constructed `{struct.model.qualified_name}`.")
    src.open("pub fn defaults() -> crate::Result<Self>")
    src.line("crate::runtime::ensure()?;")
    src.line("let mut __result = Self::zeroed();")
    src.line(f"let __status = unsafe {{ crate::native::{struct.init.name}(&mut __result) }};")
    src.line("crate::runtime::check(__status)?;")
    src.line("Ok(__result)")
    src.close()
    src.line()
    src.line("#[allow(dead_code)]")
    src.open("pub(crate) fn zeroed() -> Self")
    src.line("unsafe { ::core::mem::zeroed() }")
    src.close()
    src.close()
    _nested(src, struct)


def field_names(struct: StructPlan) -> list[str]:
    """The Rust names of the members of a struct, in order."""
    taken: set[str] = set()
    names = []
    for member in struct.fields:
        name = unique_name(identifier(snake(member.model.name)), frozenset(taken))
        taken.add(name)
        names.append(name)
    return names


def _field_type(type_: ScalarType | EnumRef | StructRef, names: Names) -> str:
    if isinstance(type_, ScalarType):
        return scalar(type_.c_name)
    if isinstance(type_, EnumRef):
        return names.enums[names.enum_plans[type_.usr].c_type]
    return names.structs[names.struct_plans[type_.usr].c_type]


def _function(
    src: Source,
    plan: ModulePlan,
    call: CallablePlan,
    names: Names,
    taken: dict[str, str],
    *,
    declaring: ClassPlan | None,
    called: str | None = None,
) -> None:
    name = called if called is not None else callable_name(call)
    if name in taken:
        raise GenerationError(
            [
                Diagnostic(
                    f"'{call.function.description}' gets the Rust name '{name}', which "
                    f"'{taken[name]}' has",
                    call.location,
                )
            ]
        )
    taken[name] = call.function.description
    lowered = lower_callable(call, names, plan, declaring=declaring)
    src.function(name, lowered, call.function.description)


__all__ = [
    "FfiKind",
    "Target",
    "build_names",
    "field_names",
    "header_module",
    "header_source",
    "native_source",
    "targets",
]
