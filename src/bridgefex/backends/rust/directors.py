# SPDX-License-Identifier: Apache-2.0
"""The directors in the Rust bindings: a class that asks for a director gets a trait, whose methods
are its virtual methods, and a function that makes an object of the class (a subclass, in C++)
whose virtual methods run those of a value that implements the trait (see
:class:`bridgefex.plan.DirectorPlan`).

An override is a method of the trait: ``fn area(&self, base: &ShapeBase<'_>) -> Result<f64>``. The
methods that are not pure virtual have a default that runs the implementation of the class (through
``base``, which holds the director), so a value implements what it overrides; the pure ones are
required, which is what makes a value that does not implement one a compile error. C++ calls the
overrides through the functions of a vtable (one fixed function for each virtual method, generic
over the value), which find the value by the ``user_data`` of the vtable."""

from __future__ import annotations

from dataclasses import dataclass

from ...model import (
    ClassForm,
    ClassRef,
    ContainerKind,
    ContainerType,
    EnumRef,
    ScalarType,
    StringType,
    StructRef,
)
from ...naming import unique_name
from ...plan import CallbackPart, ClassPlan, DirectorEntry, ModulePlan
from .lower import RUNTIME, Names, element_type, lower_callable
from .mapping import CORE, TEXT, Unsupported, scalar
from .naming import LOCAL_PREFIX, identifier, parameter, snake, type_name
from .source import Source

L = LOCAL_PREFIX

NATIVE = "crate::native"
OPTION = "::core::option::Option"


def supported_part(part: CallbackPart) -> bool:
    """True if the types of an argument or of a result can be those of an override in Rust."""
    type_ = part.type
    if isinstance(type_, ContainerType):
        element = part.element
        if element is None:
            return False
        kind = element.type
        return (
            isinstance(kind, ScalarType | StringType)
            or (isinstance(kind, EnumRef) and element.enum is not None)
            or (isinstance(kind, StructRef) and element.struct is not None)
        )
    if isinstance(type_, ClassRef):
        return part.cls is not None
    if isinstance(type_, EnumRef):
        return part.enum is not None
    if isinstance(type_, StructRef):
        return part.struct is not None
    return isinstance(type_, ScalarType | StringType)


def keeps(entry: DirectorEntry) -> bool:
    """The implementation of the class keeps what it is given, or a pointer to the object (the
    annotations ``retain`` and ``this = "retain"``): what an override gets lives for the call, so
    it cannot pass it on."""
    base = entry.base
    return base is not None and (
        base.retains_this or any("retain" in param.words for param in base.params)
    )


def supported(entry: DirectorEntry) -> bool:
    """True if Rust can override the virtual method (the other ones keep the implementation of the
    class)."""
    return (
        not keeps(entry)
        and supported_part(entry.callback.result)
        and all(supported_part(part) for part in entry.callback.arguments)
    )


@dataclass(frozen=True, slots=True)
class Slot:
    """A virtual method that the trait of a director has: the method of the trait, the method of
    the object that runs the implementation of the class, and the member of the vtable."""

    entry: DirectorEntry
    name: str
    base_name: str
    field: str
    parameters: tuple[str, ...]
    """The names of the parameters of the method (without the one that is the object)."""

    context: str
    """The name of the parameter that is the object (``base``)."""


@dataclass(frozen=True, slots=True)
class DirectorNames:
    """The names that Rust gives the director of a class."""

    trait: str
    base: str
    native: str
    """The path of the type of the director in ``native.rs``."""

    vtable: str
    slots: tuple[Slot, ...]


RESERVED_BASE = frozenset({"object", "director"})
"""What the object of an override has besides the base calls (a virtual method called like one of
these gets a trailing underscore)."""


def eligible(cls: ClassPlan) -> bool:
    """True if Rust can derive from the class: its director exists and every pure virtual method
    has types that an override can have."""
    director = cls.director
    return director is not None and all(
        supported(entry) for entry in director.entries if entry.is_pure
    )


def overridable(cls: ClassPlan) -> bool:
    """True if Rust gets a trait for the class: it can derive from it, and has a virtual method
    to override (the others keep the implementation of the class, and a director of them would be
    the class itself)."""
    director = cls.director
    return (
        director is not None
        and eligible(cls)
        and any(supported(entry) for entry in director.entries)
    )


def vtable_fields(cls: ClassPlan) -> dict[str, str]:
    """The member of the Rust vtable of every virtual method of the director, by the field of the
    C one (unique, and not a keyword): the vtable that ``native.rs`` declares has them all, whether
    Rust overrides the method or not."""
    assert cls.director is not None
    taken: set[str] = {"user_data", "release"}
    fields: dict[str, str] = {}
    for entry in cls.director.entries:
        name = unique_name(identifier(entry.field), frozenset(taken))
        taken.add(name)
        fields[entry.field] = name
    return fields


def build(cls: ClassPlan, taken: set[str]) -> DirectorNames | None:
    """The names of the director of a class, or None if Rust cannot derive from it. ``taken`` is
    what the module of the header defines already (the names it adds are added to it)."""
    director = cls.director
    if director is None or not overridable(cls):
        return None
    # A class called `None` is `None_` (the name of a type must not be that of a value of the
    # prelude), which would not be camel case with a suffix.
    name = type_name(cls.model.name).rstrip("_")
    trait = unique_name(f"{name}Virtuals", frozenset(taken))
    taken.add(trait)
    base = unique_name(f"{name}Base", frozenset(taken))
    taken.add(base)
    fields = vtable_fields(cls)
    slots: list[Slot] = []
    methods: set[str] = set()
    for entry in director.entries:
        if not supported(entry):
            continue
        method = unique_name(identifier(snake(entry.field)), frozenset(methods))
        methods.add(method)
        base_name = f"{method}_" if method in RESERVED_BASE else method
        parameters: list[str] = []
        declared = entry.base.params if entry.base is not None else ()
        for position in range(len(entry.callback.arguments)):
            if position < len(declared):
                word = declared[position].name
            elif position < len(entry.method.parameters):
                word = entry.method.parameters[position].name
            else:
                word = f"arg{position + 1}"
            chosen = unique_name(parameter(word or f"arg{position + 1}"), frozenset(parameters))
            parameters.append(chosen)
        context = unique_name("base", frozenset(parameters))
        slots.append(
            Slot(entry, method, base_name, fields[entry.field], tuple(parameters), context)
        )
    if not slots:
        # Nothing that Rust can override: the director would be the class itself.
        return None
    return DirectorNames(
        trait=trait,
        base=base,
        native=f"{NATIVE}::{director.director_type}",
        vtable=f"{NATIVE}::{director.vtable_type}",
        slots=tuple(slots),
    )


# The types of an override ---------------------------------------------------------------------


def _object_path(part: CallbackPart, names: Names) -> str:
    assert part.cls is not None
    return names.classes[part.cls.c_type]


def argument_type(part: CallbackPart, names: Names) -> str:
    """The type of an argument of an override, as Rust shows what C++ gives: borrowed for the
    call (a text, a struct, a slice, an object that C++ lends), or owned (an object that C++
    gives up)."""
    type_ = part.type
    if isinstance(type_, ScalarType) and not type_.is_void:
        return scalar(type_.c_name)
    if isinstance(type_, EnumRef) and part.enum is not None:
        return names.enums[part.enum.c_type]
    if isinstance(type_, StructRef) and part.struct is not None:
        return f"&{names.structs[part.struct.c_type]}"
    if isinstance(type_, StringType):
        return "&str" if type_.sized else f"{OPTION}<&str>"
    if isinstance(type_, ContainerType):
        item = element_type(part.element, names, "&str")
        return f"&[{item}; {type_.length}]" if type_.kind is ContainerKind.ARRAY else f"&[{item}]"
    if isinstance(type_, ClassRef) and part.cls is not None:
        path = _object_path(part, names)
        if type_.form is ClassForm.UNIQUE:
            return f"{OPTION}<crate::Owned<{path}>>"
        constant = type_.form in (ClassForm.CONST_REFERENCE, ClassForm.CONST_POINTER)
        borrowed = f"&{path}" if constant else f"&mut {path}"
        if type_.form in (ClassForm.POINTER, ClassForm.CONST_POINTER):
            return f"{OPTION}<{borrowed}>"
        return borrowed
    raise Unsupported(f"an override that takes '{type_.cpp_spelling}'")


def result_type(part: CallbackPart, names: Names) -> str:
    """The type that an override gives (inside the ``Result`` that it returns)."""
    type_ = part.type
    if isinstance(type_, ScalarType):
        return "()" if type_.is_void else scalar(type_.c_name)
    if isinstance(type_, EnumRef) and part.enum is not None:
        return names.enums[part.enum.c_type]
    if isinstance(type_, StructRef) and part.struct is not None:
        return names.structs[part.struct.c_type]
    if isinstance(type_, StringType):
        return "::std::string::String"
    if isinstance(type_, ContainerType):
        item = element_type(part.element, names, "::std::string::String")
        if type_.kind is ContainerKind.ARRAY:
            return f"[{item}; {type_.length}]"
        return f"::std::vec::Vec<{item}>"
    if isinstance(type_, ClassRef) and part.cls is not None:
        return f"{OPTION}<crate::Owned<{_object_path(part, names)}>>"
    raise Unsupported(f"an override that gives '{type_.cpp_spelling}'")


# What C passes -------------------------------------------------------------------------------


def _raw_element(part: CallbackPart, names: Names) -> str:
    """The type of an element of a container as the C layer has it."""
    element = part.element
    assert element is not None
    kind = element.type
    if isinstance(kind, EnumRef):
        assert element.enum is not None
        return scalar(element.enum.model.underlying.c_name)
    if isinstance(kind, StringType):
        return TEXT
    return element_type(element, names, TEXT)


def native_arguments(part: CallbackPart, names: Names) -> list[str]:
    """The types of the C parameters that carry an argument of an override."""
    type_ = part.type
    if isinstance(type_, ScalarType):
        return [scalar(type_.c_name)]
    if isinstance(type_, EnumRef):
        assert part.enum is not None
        return [scalar(part.enum.model.underlying.c_name)]
    if isinstance(type_, StructRef):
        assert part.struct is not None
        return [f"*const {names.structs[part.struct.c_type]}"]
    if isinstance(type_, StringType):
        pointer = f"*const {CORE}::c_char"
        return [pointer, "usize"] if type_.sized else [pointer]
    if isinstance(type_, ContainerType):
        pointer = f"*const {_raw_element(part, names)}"
        return [pointer] if type_.kind is ContainerKind.ARRAY else [pointer, "usize"]
    assert isinstance(type_, ClassRef)
    assert part.cls is not None
    path = _object_path(part, names)
    constant = type_.form in (ClassForm.CONST_REFERENCE, ClassForm.CONST_POINTER)
    return [f"*const {path}" if constant else f"*mut {path}"]


def native_result(part: CallbackPart, names: Names) -> str | None:
    """The type of the C parameter that the result of an override is written through (None for
    ``void``)."""
    type_ = part.type
    if isinstance(type_, ScalarType):
        return None if type_.is_void else f"*mut {scalar(type_.c_name)}"
    if isinstance(type_, EnumRef):
        assert part.enum is not None
        return f"*mut {scalar(part.enum.model.underlying.c_name)}"
    if isinstance(type_, StructRef):
        assert part.struct is not None
        return f"*mut {names.structs[part.struct.c_type]}"
    if isinstance(type_, StringType):
        return f"*mut {NATIVE}::{names.sinks.string_type}"
    if isinstance(type_, ContainerType):
        return f"*mut {NATIVE}::{names.sinks.vector_type}"
    assert isinstance(type_, ClassRef)
    assert part.cls is not None
    return f"*mut *mut {_object_path(part, names)}"


def native_parameters(entry: DirectorEntry, names: Names) -> list[str]:
    """The Rust types of the parameters of the function that C++ calls for a virtual method,
    ``user_data`` first."""
    types = [f"*mut {CORE}::c_void"]
    for part in entry.callback.arguments:
        types += native_arguments(part, names)
    out = native_result(entry.callback.result, names)
    if out is not None:
        types.append(out)
    return types


# native.rs -----------------------------------------------------------------------------------


def native_declarations(src: Source, plan: ModulePlan, cls: ClassPlan, names: Names) -> None:
    """The types of ``native.rs`` of the director of a class: the director (opaque) and the
    vtable, which has a member for each virtual method."""
    director = cls.director
    assert director is not None
    fields = vtable_fields(cls)
    src.line()
    src.line("#[repr(C)]")
    src.open(f"pub(crate) struct {director.director_type}")
    src.line("_data: [u8; 0],")
    src.line("_marker: ::core::marker::PhantomData<(*mut u8, ::core::marker::PhantomPinned)>,")
    src.close()
    src.line()
    src.line("#[repr(C)]")
    src.open(f"pub(crate) struct {director.vtable_type}")
    src.line(f"pub(crate) user_data: *mut {CORE}::c_void,")
    src.line(f'pub(crate) release: {OPTION}<unsafe extern "C" fn(*mut {CORE}::c_void)>,')
    for entry in director.entries:
        try:
            types = native_parameters(entry, names)
        except Unsupported:
            # Not overridable in Rust, and the member is NULL: any function pointer will do.
            types = [f"*mut {CORE}::c_void"]
        src.line(
            f'pub(crate) {fields[entry.field]}: {OPTION}<unsafe extern "C" fn({", ".join(types)})>,'
        )
    src.close()


def sink_declarations(src: Source, names: Names) -> None:
    """The sinks of the runtime that the functions of a vtable give a result to."""
    sinks = names.sinks
    for sink in (sinks.string_type, sinks.vector_type):
        src.line("#[repr(C)]")
        src.open(f"pub(crate) struct {sink}")
        src.line("_data: [u8; 0],")
        src.line("_marker: ::core::marker::PhantomData<(*mut u8, ::core::marker::PhantomPinned)>,")
        src.close()
        src.line()
    src.open('extern "C"')
    src.line(
        f"pub(crate) fn {sinks.string_set}(sink: *mut {sinks.string_type}, "
        f"data: *const {CORE}::c_char, size: usize);"
    )
    src.line(
        f"pub(crate) fn {sinks.vector_set}(sink: *mut {sinks.vector_type}, "
        f"data: *const {CORE}::c_void, count: usize, element_size: usize);"
    )
    src.line(
        f"pub(crate) fn {sinks.vector_set_strings}(sink: *mut {sinks.vector_type}, "
        f"items: *const {TEXT}, count: usize);"
    )
    src.close()


# The header module ----------------------------------------------------------------------------


def trait_source(src: Source, cls: ClassPlan, d: DirectorNames, names: Names) -> None:
    """The trait that a value implements to override the virtual methods of the class."""
    src.prose(
        f"The virtual methods of `{cls.model.qualified_name}` that a value of Rust can override: "
        f"`{cls.model.name}::derive` makes an object whose virtual methods run those of the value "
        "(C++ calls them on any thread, so the value is `Send + Sync`, and it is kept until the "
        "object is destroyed)."
    )
    src.prose(
        "A method that is not pure virtual runs the implementation of the class unless it is "
        "implemented; one that is must be. The `Err` of a method (or its panic) is returned by the "
        "call that made C++ run it, once C++ returns, and the methods of that call that C++ runs "
        "after it do not run."
    )
    src.open(f"pub trait {d.trait}: ::core::marker::Send + ::core::marker::Sync + 'static")
    for position, slot in enumerate(d.slots):
        if position:
            src.line()
        entry = slot.entry
        src.doc(entry.description + (" (pure virtual)" if entry.is_pure else ""))
        parameters = ["&self", f"{slot.context}: &{d.base}<'_>"]
        for name, part in zip(slot.parameters, entry.callback.arguments, strict=True):
            parameters.append(f"{name}: {argument_type(part, names)}")
        returns = f"crate::Result<{result_type(entry.callback.result, names)}>"
        head = f"fn {slot.name}({', '.join(parameters)}) -> {returns}"
        if entry.is_pure:
            if len(head) + 8 <= 100:
                src.line(f"{head};")
            else:
                src.line(f"fn {slot.name}(")
                for parameter_ in parameters:
                    src.line(f"    {parameter_},")
                src.line(f") -> {returns};")
            continue
        forwarded = ", ".join(slot.parameters)
        body = f"{slot.context}.{slot.base_name}({forwarded})"
        if len(head) + 8 <= 100:
            src.open(head)
        else:
            src.line(f"fn {slot.name}(")
            for parameter_ in parameters:
                src.line(f"    {parameter_},")
            src.open(f") -> {returns}")
        src.line(body)
        src.close()
    src.close()


def base_source(
    src: Source, plan: ModulePlan, cls: ClassPlan, d: DirectorNames, names: Names
) -> None:
    """The object that an override runs on: the implementations of the class are its methods."""
    src.prose(
        f"What an override of `{cls.model.qualified_name}` runs on: its methods are the "
        "implementations of the class (what `super` is in other languages), and `object` is the "
        "object itself, whose methods run the overrides. It lives for the call of the override "
        "only."
    )
    src.open(f"pub struct {d.base}<'a>")
    src.line(f"object: &'a {names.classes[cls.c_type]},")
    # Read by the base calls, of which a class may have none.
    src.line("#[allow(dead_code)]")
    src.line(f"director: *mut {d.native},")
    src.close()
    src.line()
    src.open(f"impl<'a> {d.base}<'a>")
    src.line("/// # Safety")
    src.line("///")
    src.line("/// `object` and `director` are those that C++ made, alive during the call.")
    src.open(
        f"pub(crate) unsafe fn {L}new(object: *mut {CORE}::c_void, "
        f"director: *mut {CORE}::c_void) -> {d.base}<'a>"
    )
    src.open(d.base)
    src.line("object: unsafe { &*object.cast() },")
    src.line("director: director.cast(),")
    src.close()
    src.close()
    src.line()
    src.prose("The object that the override is for. Its virtual methods run the overrides again.")
    src.open(f"pub fn object(&self) -> &'a {names.classes[cls.c_type]}")
    src.line("self.object")
    src.close()
    for slot in d.slots:
        entry = slot.entry
        if entry.base is None:
            continue
        src.line()
        lowered = lower_callable(entry.base, names, plan, declaring=cls)
        src.function(
            slot.base_name,
            lowered,
            entry.description + ": the implementation of the class",
            visibility="pub",
        )
    src.close()


def vtable_source(src: Source, cls: ClassPlan, d: DirectorNames, names: Names) -> None:
    """``__vtable``: the vtable that C++ gets, with a function for each virtual method that the
    trait has (the other members are NULL: the implementation of the class runs)."""
    director = cls.director
    assert director is not None
    fields = vtable_fields(cls)
    src.prose(
        "The vtable of a director whose overrides are those of `T`: its `user_data` is what "
        "`Held::share` gave."
    )
    src.open(f"fn {L}vtable<T: {d.trait}>(data: *mut {CORE}::c_void) -> {d.vtable}")
    by_field = {slot.entry.field: slot for slot in d.slots}
    for slot in d.slots:
        src.lines_of(_thunk(d, slot, names))
        src.line()
    src.open(d.vtable)
    src.line("user_data: data,")
    src.line(f"release: {OPTION}::Some({RUNTIME}::release_held::<T>),")
    for entry in director.entries:
        found = by_field.get(entry.field)
        if found is not None:
            src.line(f"{fields[entry.field]}: {OPTION}::Some({L}{found.name}::<T>),")
        else:
            src.line(f"{fields[entry.field]}: {OPTION}::None,")
    src.close()
    src.close()


@dataclass(slots=True)
class _Bound:
    """An argument of an override, as the function that C++ calls turns it into what the method
    takes."""

    parameters: list[str]
    """The parameters of the function of C that carry it."""

    adopt: list[str]
    """What takes the object that C++ gives up, before anything can fail."""

    prepare: list[str]
    """What the call of the method needs first (a text, a list)."""

    argument: str
    """What the method is passed."""


def _bind_text(local: str, type_: StringType, types: list[str], position: int) -> _Bound:
    if type_.sized:
        return _Bound(
            [f"{local}: {types[position]}", f"{local}_size: {types[position + 1]}"],
            [],
            [f"let {local}_text = unsafe {{ {RUNTIME}::text({local}, {local}_size) }};"],
            f"&*{local}_text",
        )
    return _Bound(
        [f"{local}: {types[position]}"],
        [],
        [f"let {local}_text = unsafe {{ {RUNTIME}::c_text({local}) }};"],
        f"{local}_text.as_deref()",
    )


def _bind_container(
    local: str, part: CallbackPart, types: list[str], position: int, names: Names
) -> _Bound:
    type_ = part.type
    element = part.element
    assert isinstance(type_, ContainerType)
    assert element is not None
    array = type_.kind is ContainerKind.ARRAY
    parameters = [f"{local}: {types[position]}"]
    if not array:
        parameters.append(f"{local}_size: {types[position + 1]}")
    count = type_.length if array else f"{local}_size"
    if isinstance(element.type, StringType):
        prepare = [
            f"let {local}_items = unsafe {{ {RUNTIME}::items({local}, {count}) }};",
            f"let {local}_owned = {RUNTIME}::texts({local}_items);",
        ]
        if array:
            prepare.append(
                f"let {local}_refs: [&str; {type_.length}] = "
                f"::core::array::from_fn(|index| {local}_owned[index].as_str());"
            )
        else:
            prepare.append(
                f"let {local}_refs: ::std::vec::Vec<&str> = "
                f"{local}_owned.iter().map(::std::string::String::as_str).collect();"
            )
        return _Bound(parameters, [], prepare, f"&{local}_refs")
    item = element_type(element, names, "&str")
    if array:
        argument = f"unsafe {{ &*{local}.cast::<[{item}; {type_.length}]>() }}"
    else:
        argument = f"unsafe {{ {RUNTIME}::items({local}.cast::<{item}>(), {count}) }}"
    return _Bound(parameters, [], [], argument)


def _bind_object(
    local: str, part: CallbackPart, types: list[str], position: int, names: Names
) -> _Bound:
    type_ = part.type
    assert isinstance(type_, ClassRef)
    parameters = [f"{local}: {types[position]}"]
    path = _object_path(part, names)
    if type_.form is ClassForm.UNIQUE:
        # Given up to the override: owned from now on, so that it is destroyed also if the
        # override does not run.
        adopt = [f"let {local} = unsafe {{ crate::Owned::<{path}>::from_raw({local}) }};"]
        return _Bound(parameters, adopt, [], local)
    constant = type_.form in (ClassForm.CONST_REFERENCE, ClassForm.CONST_POINTER)
    if type_.form in (ClassForm.POINTER, ClassForm.CONST_POINTER):
        view = "as_ref" if constant else "as_mut"
        return _Bound(parameters, [], [], f"unsafe {{ {local}.{view}() }}")
    return _Bound(
        parameters, [], [], f"unsafe {{ &*{local} }}" if constant else f"unsafe {{ &mut *{local} }}"
    )


def _bind(
    index: int, part: CallbackPart, types: list[str], position: int, names: Names
) -> tuple[_Bound, int]:
    """(how the argument arrives and is passed, the number of C parameters that carry it)."""
    local = f"{L}a{index}"
    type_ = part.type
    if isinstance(type_, StringType):
        return _bind_text(local, type_, types, position), 2 if type_.sized else 1
    if isinstance(type_, ContainerType):
        return _bind_container(local, part, types, position, names), (
            1 if type_.kind is ContainerKind.ARRAY else 2
        )
    if isinstance(type_, ClassRef):
        return _bind_object(local, part, types, position, names), 1
    parameters = [f"{local}: {types[position]}"]
    if isinstance(type_, EnumRef):
        assert part.enum is not None
        return _Bound(parameters, [], [], f"{names.enums[part.enum.c_type]}({local})"), 1
    if isinstance(type_, StructRef):
        return _Bound(parameters, [], [], f"unsafe {{ &*{local} }}"), 1
    return _Bound(parameters, [], [], local), 1


def _thunk(d: DirectorNames, slot: Slot, names: Names) -> list[str]:
    """The function that C++ calls for a virtual method: it converts what C++ gives, runs the
    method of the value (which can fail, or panic: both are kept for the call that waits for C++)
    and gives C++ the result."""
    entry = slot.entry
    types = native_parameters(entry, names)
    parameters = [f"data: {types[0]}"]
    adopt: list[str] = []
    prepare: list[str] = []
    arguments = [f"&{L}base"]
    position = 1
    for index, part in enumerate(entry.callback.arguments):
        bound, width = _bind(index, part, types, position, names)
        position += width
        parameters += bound.parameters
        adopt += bound.adopt
        prepare += bound.prepare
        arguments.append(bound.argument)
    result = entry.callback.result
    out = native_result(result, names)
    if out is not None:
        parameters.append(f"out: {out}")
    work = [
        f"let {L}base = unsafe {{ {d.base}::{L}new({L}object, {L}director) }};",
        *prepare,
        *_call_and_check(f"{L}this.{slot.name}({', '.join(arguments)})", result),
    ]
    give = _give(result, names)
    lines = [
        f'unsafe extern "C" fn {L}{slot.name}<T: {d.trait}>(',
        *(f"    {parameter_}," for parameter_ in parameters),
        ") {",
        f"    let {L}held = unsafe {{ {RUNTIME}::Held::<T>::active(data) }};",
        *(f"    {line}" for line in adopt),
        f"    let {L}done = {L}held.run(move |{L}this, {L}object, {L}director| {{",
        *(f"        {line}" for line in work),
        "    });",
    ]
    if give:
        lines += [
            f"    if let {OPTION}::Some({L}value) = {L}done {{",
            *(f"        {line}" for line in give),
            "    }",
        ]
    else:
        lines.append(f"    let _ = {L}done;")
    lines.append("}")
    return lines


def _call_and_check(call: str, result: CallbackPart) -> list[str]:
    """The call of the method of the value, and what is checked of its result before C++ gets it
    (an enum without a fixed type holds the values that its enumerators can make, and C++ does not
    define the others)."""
    valid = result.enum.model.valid_range if result.enum is not None else None
    if valid is None:
        return [call]
    return [
        f"let {L}value = {call}?;",
        f"if !({valid[0]}..={valid[1]}).contains(&({L}value.0 as i128)) {{",
        "    return Err(crate::Error::new(",
        "        crate::ErrorKind::InvalidArgument,",
        f'        format!("an override returned {{}}: the enum has {valid[0]}..{valid[1]}", '
        f"{L}value.0),",
        "    ));",
        "}",
        f"Ok({L}value)",
    ]


def _give(result: CallbackPart, names: Names) -> list[str]:
    """What gives C++ the result of an override (``__value``): written where C++ says, or to the
    sink that it gives."""
    type_ = result.type
    value = f"{L}value"
    if isinstance(type_, ScalarType):
        return [] if type_.is_void else [f"unsafe {{ *out = {value} }};"]
    if isinstance(type_, EnumRef):
        return [f"unsafe {{ *out = {value}.0 }};"]
    if isinstance(type_, StructRef):
        return [f"unsafe {{ *out = {value} }};"]
    if isinstance(type_, StringType):
        return [
            f"unsafe {{ {NATIVE}::{names.sinks.string_set}(out, {value}.as_ptr().cast(), "
            f"{value}.len()) }};"
        ]
    if isinstance(type_, ContainerType):
        element = result.element
        assert element is not None
        if isinstance(element.type, StringType):
            return [
                f"let {L}refs: ::std::vec::Vec<&str> = "
                f"{value}.iter().map(::std::string::String::as_str).collect();",
                f"let {L}texts = {RUNTIME}::NativeText::all(&{L}refs);",
                f"unsafe {{ {NATIVE}::{names.sinks.vector_set_strings}(out, {L}texts.as_ptr(), "
                f"{L}texts.len()) }};",
            ]
        raw = _raw_element(result, names)
        count = type_.length if type_.kind is ContainerKind.ARRAY else f"{value}.len()"
        return [
            f"unsafe {{ {NATIVE}::{names.sinks.vector_set}(out, {value}.as_ptr().cast(), {count}, "
            f"::core::mem::size_of::<{raw}>()) }};"
        ]
    assert isinstance(type_, ClassRef)
    return [f"unsafe {{ *out = {value}.map_or(::core::ptr::null_mut(), crate::Owned::into_raw) }};"]


__all__ = [
    "DirectorNames",
    "Slot",
    "base_source",
    "build",
    "eligible",
    "native_declarations",
    "sink_declarations",
    "supported",
    "trait_source",
    "vtable_fields",
    "vtable_source",
]
