// SPDX-License-Identifier: Apache-2.0
// Round trip through the generated Rust bindings of the "directors" case: values of Rust that
// implement the trait of a class (`ShapeVirtuals`...) override its virtual methods, which C++ calls
// back, from the call that waits for it or from a thread of its own.
//
// tests/test_rust_roundtrip.py builds this file as the main.rs of a crate that depends on the
// generated one, and runs it with the library of the case on the library path.

use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicI32, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

use drc::shape::{
    Beam, BeamBase, BeamVirtuals, Circle, CircleBase, CircleVirtuals, Dot, Holder, Mode, Plain,
    Point, Shape, ShapeBase, ShapeVirtuals,
};
use drc::stage::{Stage, StageBase, StageVirtuals};
use drc::{Error, ErrorKind, Owned, Result};

fn check(condition: bool, what: &str) {
    assert!(condition, "check failed: {what}");
}

fn alive() -> i32 {
    Shape::alive().expect("alive")
}

/// The text of the payload of a panic.
fn message(payload: &(dyn std::any::Any + Send)) -> String {
    if let Some(text) = payload.downcast_ref::<&str>() {
        (*text).to_string()
    } else if let Some(text) = payload.downcast_ref::<String>() {
        text.clone()
    } else {
        "?".to_string()
    }
}

/// How many values of Rust are alive: a director holds the value that overrides until C++
/// destroys the object.
struct Live(Arc<AtomicUsize>);

impl Live {
    fn new(count: &Arc<AtomicUsize>) -> Live {
        count.fetch_add(1, Ordering::SeqCst);
        Live(Arc::clone(count))
    }
}

impl Drop for Live {
    fn drop(&mut self) {
        self.0.fetch_sub(1, Ordering::SeqCst);
    }
}

/// What a `Square` records, which the test reads after C++ called the overrides.
#[derive(Default)]
struct Seen {
    scaled: Mutex<f64>,
    reason: AtomicI32,
}

/// Overrides almost everything, with every kind of type that crosses.
struct Square {
    seen: Arc<Seen>,
    _live: Option<Live>,
}

impl Square {
    fn new() -> Square {
        Square { seen: Arc::new(Seen::default()), _live: None }
    }
}

impl ShapeVirtuals for Square {
    fn area(&self, _: &ShapeBase<'_>) -> Result<f64> {
        Ok(4.0)
    }

    // The implementation of C++ is `base.name()`, and not this method.
    fn name(&self, base: &ShapeBase<'_>) -> Result<String> {
        Ok(format!("sq:{}", base.name()?))
    }

    fn sides(&self, _: &ShapeBase<'_>) -> Result<i32> {
        Ok(4)
    }

    fn center(&self, _: &ShapeBase<'_>) -> Result<Point> {
        Ok(Point { x: 2.0, y: 4.0 })
    }

    fn mode(&self, _: &ShapeBase<'_>, requested: Mode) -> Result<Mode> {
        Ok(if requested == Mode::ON { Mode::OFF } else { Mode(5) })
    }

    fn scale(&self, _: &ShapeBase<'_>, factor: f64) -> Result<()> {
        *self.seen.scaled.lock().unwrap() = factor;
        Ok(())
    }

    fn add_int32_int32(&self, _: &ShapeBase<'_>, a: i32, b: i32) -> Result<i32> {
        Ok(a * b)
    }

    fn add_double_double(&self, _: &ShapeBase<'_>, a: f64, b: f64) -> Result<f64> {
        Ok(a - b)
    }

    fn greet(
        &self,
        base: &ShapeBase<'_>,
        who: &str,
        tag: &str,
        mark: Option<&str>,
    ) -> Result<String> {
        Ok(format!("{}|{tag}|{who}|{}", mark.unwrap_or("?"), base.greet(who, tag, mark)?))
    }

    fn quiet(&self, _: &ShapeBase<'_>) -> Result<i32> {
        Ok(9)
    }

    fn peek(&self, _: &ShapeBase<'_>, holder: &Holder) -> Result<i32> {
        Ok(if holder.empty()? { 10 } else { 20 })
    }

    // The objects of C++ that the override gets are the ones whose methods it calls.
    fn compare(&self, base: &ShapeBase<'_>, other: &Shape) -> Result<f64> {
        Ok(base.object().area()? - other.area()? + 100.0)
    }

    fn same(&self, base: &ShapeBase<'_>, other: Option<&Shape>) -> Result<bool> {
        Ok(other.is_some_and(|other| std::ptr::eq(other, base.object())))
    }

    fn grow(&self, _: &ShapeBase<'_>, beam: &mut Beam) -> Result<i32> {
        Ok(beam.call_length()? + 100)
    }

    // An object that C++ gives up: owned from now on, destroyed when it is dropped.
    fn adopt(&self, _: &ShapeBase<'_>, beam: Option<Owned<Beam>>) -> Result<i32> {
        match beam {
            Some(beam) => Ok(beam.call_length()? + 100),
            None => Ok(-1),
        }
    }

    fn make_beam(&self, _: &ShapeBase<'_>, length: i32) -> Result<Option<Owned<Beam>>> {
        Ok(Some(Beam::new(length * 2)?))
    }

    fn total(&self, base: &ShapeBase<'_>, values: &[i32]) -> Result<i32> {
        Ok(base.total(values)? * 2)
    }

    fn numbers(&self, base: &ShapeBase<'_>, values: &[i32]) -> Result<Vec<i32>> {
        let mut result = base.numbers(values)?;
        result.push(99);
        Ok(result)
    }

    fn words(&self, _: &ShapeBase<'_>, input: &[&str]) -> Result<Vec<String>> {
        Ok(input.iter().map(|word| format!("{word}?")).collect())
    }

    fn modes(&self, _: &ShapeBase<'_>, wanted: &[Mode]) -> Result<Vec<Mode>> {
        Ok(wanted.iter().rev().copied().collect())
    }

    fn points(&self, _: &ShapeBase<'_>, list: &[Point]) -> Result<Vec<Point>> {
        Ok(list.iter().map(|point| Point { x: point.x + 2.0, y: point.y }).collect())
    }

    fn flags(&self, _: &ShapeBase<'_>, input: &[bool]) -> Result<Vec<bool>> {
        Ok(input.iter().map(|flag| !flag).collect())
    }

    fn triple(&self, _: &ShapeBase<'_>, values: &[f64; 3]) -> Result<[f64; 3]> {
        Ok([values[0] * 1.5, values[1] * 1.5, values[2] * 1.5])
    }

    // A protected virtual method.
    fn changed(&self, base: &ShapeBase<'_>, reason: i32) -> Result<()> {
        self.seen.reason.store(reason, Ordering::SeqCst);
        base.changed(reason * 2)
    }
}

/// Implements what the class leaves pure, and nothing else.
struct Labelled;

impl ShapeVirtuals for Labelled {
    fn area(&self, _: &ShapeBase<'_>) -> Result<f64> {
        Ok(1.0)
    }
}

/// A class derived from one that is not abstract.
struct Disc;

impl CircleVirtuals for Disc {
    // The implementation of Circle: 3 * r * r.
    fn area(&self, base: &CircleBase<'_>) -> Result<f64> {
        Ok(100.0 + base.area()?)
    }

    fn name(&self, _: &CircleBase<'_>) -> Result<String> {
        Ok("disc".to_string())
    }
}

/// Overrides nothing that Circle does not already have.
struct Quiet;

impl CircleVirtuals for Quiet {}

/// The failure of an override: an error, and a panic.
struct Failing {
    panic: bool,
    calls: Arc<AtomicUsize>,
}

impl ShapeVirtuals for Failing {
    fn area(&self, _: &ShapeBase<'_>) -> Result<f64> {
        self.calls.fetch_add(1, Ordering::SeqCst);
        if self.panic {
            panic!("no area");
        }
        Err(Error::new(ErrorKind::Exception, "no area"))
    }

    fn name(&self, _: &ShapeBase<'_>) -> Result<String> {
        self.calls.fetch_add(1, Ordering::SeqCst);
        if self.panic {
            // Only `area` panics (describe() runs the two in the order that the compiler picks).
            return Ok("n".to_string());
        }
        Err(Error::new(ErrorKind::Exception, "no name"))
    }
}

/// An override that calls C++ again, where the override of that call fails: the error is the one of
/// the inner call, and the override passes it on.
struct Nested(Arc<AtomicUsize>);

impl ShapeVirtuals for Nested {
    fn area(&self, _: &ShapeBase<'_>) -> Result<f64> {
        self.0.fetch_add(1, Ordering::SeqCst);
        Err(Error::new(ErrorKind::Exception, "inner"))
    }

    fn name(&self, base: &ShapeBase<'_>) -> Result<String> {
        base.object().area()?;
        Ok("unreachable".to_string())
    }
}

/// An override that passes a NULL on to the implementation of the class, which does not take one:
/// the base call fails, and the override gives that error back.
struct NullMark;

impl ShapeVirtuals for NullMark {
    fn area(&self, _: &ShapeBase<'_>) -> Result<f64> {
        Ok(1.0)
    }

    fn name(&self, base: &ShapeBase<'_>) -> Result<String> {
        base.greet("a", "b", None)
    }
}

/// A class that only has protected constructors and a protected pure virtual method.
struct Steps;

impl StageVirtuals for Steps {
    fn step(&self, _: &StageBase<'_>, mode: Mode, number: i32) -> Result<String> {
        Ok(format!("[{}{number}]", if mode == Mode::ON { "on" } else { "off" }))
    }
}

/// A beam that is its own length.
struct Plank(i32);

impl BeamVirtuals for Plank {
    fn length(&self, base: &BeamBase<'_>) -> Result<i32> {
        Ok(self.0 + base.length()?)
    }
}

fn main() -> Result<()> {
    // -- Classes that have a director work as before when nothing derives from them ------------

    {
        let circle = Circle::new(2.0)?;
        check(circle.area()? == 12.0, "a circle");
        check(circle.name()? == "round", "its name");
        check(circle.describe()? == "round: 12 units", "describe");
        check(Dot::new()?.area()? == 0.0, "a dot");
        check(Plain::new()?.value()? == 5, "a class that asks for no director");
    }
    check(alive() == 0, "nothing is alive");

    // -- A class derived from an abstract one: the pure virtual method has to be implemented ----

    let live = Arc::new(AtomicUsize::new(0));
    {
        let mut state = Square::new();
        state._live = Some(Live::new(&live));
        let seen = Arc::clone(&state.seen);
        let mut square = Shape::derive_void(state)?;
        check(alive() == 1, "one object");
        check(live.load(Ordering::SeqCst) == 1, "the director holds the value");
        check(square.area()? == 4.0, "area");
        // C++ calls the overrides: describe() uses name() and area().
        check(square.describe()? == "sq:shape: 4 units", "describe");
        check(square.name()? == "sq:shape", "name");
        check(square.sum(3, 4)? == 12, "an overload");
        check(square.sum_double(5.0, 2.0)? == 3.0, "the other overload");
        check(square.how_quiet()? == 9, "a noexcept method");
        check(square.fixed()? == 7, "final: never overridden");
        check(square.sides()? == 4, "a value");

        // Containers, in both directions: a slice of what C++ holds, and a Vec that C++ copies.
        check(square.total_of_three()? == 12, "total() is the override, which calls the base");
        check(square.call_total(&[5, 6])? == 22, "a vector of int");
        check(square.call_total(&[])? == 0, "an empty vector");
        check(square.call_numbers(&[1, 2, 3])? == [3, 2, 1, 99], "the base result, and one more");
        check(square.call_words(&["a", "bé"])? == ["a?", "bé?"], "strings");
        check(
            square.call_modes(&[Mode::ON, Mode::OFF])? == [Mode::OFF, Mode::ON],
            "enums",
        );
        check(
            square.call_points(&[Point { x: 1.0, y: 2.0 }])? == [Point { x: 3.0, y: 2.0 }],
            "structs",
        );
        check(square.call_flags(&[true, false])? == [false, true], "bool");
        check(square.call_triple(&[1.0, 2.0, 3.0])? == [1.5, 3.0, 4.5], "std::array");

        // Objects: lent to the override during the call, given to it, and given by it.
        {
            let mut holder = Holder::new()?;
            check(square.call_peek(&holder)? == 10, "a const reference to an object of C++");
            holder.put(Shape::derive_void(Square::new())?)?;
            check(square.call_peek(&holder)? == 20, "the override sees what the holder holds");
        }
        check(alive() == 1, "the holder destroyed its object");
        {
            let circle = Circle::new(1.0)?;
            check(
                square.call_compare(&circle)? == 4.0 - 3.0 + 100.0,
                "an object of C++, whose methods the override calls",
            );
            let other: &Shape = &circle;
            check(!square.call_same(Some(other))?, "another object is not this one");
        }
        check(square.call_compare(&square)? == 100.0, "the object itself is lent: its override runs");
        check(square.call_same(Some(&*square))?, "and it is the same object");
        check(!square.call_same(None)?, "NULL is None");
        {
            let mut beam = Beam::new(7)?;
            check(square.call_grow(&mut beam)? == 107, "a reference that is not const");
        }
        check(square.call_adopt(Beam::new(3)?)? == 103, "an object that C++ gives up to the override");
        let made = square.call_make_beam(5)?.expect("a beam");
        check(made.call_length()? == 10, "an object that the override gives to C++");
        drop(made);
        check(
            square.middle(Point { x: 4.0, y: 0.0 })? == Point { x: 3.0, y: 2.0 },
            "structs go both ways",
        );
        check(square.choose(Mode::ON)? == Mode::OFF && square.choose(Mode::OFF)? == Mode(5), "enums");
        check(
            square.welcome("Ann")? == ">>|hello|Ann|>> hello Ann, I am sq:shape",
            "strings go both ways",
        );
        check(square.scaled_area(3.0)? == 4.0, "void with an argument");
        check(*seen.scaled.lock().unwrap() == 3.0, "and the override ran");
        square.notify(5)?; // a protected virtual method, overridden
        check(seen.reason.load(Ordering::SeqCst) == 5 && square.last_reason()? == 10, "protected");
    }
    check(alive() == 0, "dropped");
    check(live.load(Ordering::SeqCst) == 0, "C++ released the value of Rust");

    // -- The constructors of the class are those of the director -------------------------------

    {
        let labelled = Shape::derive_string_int32(Labelled, "box", 3)?;
        check(labelled.name()? == "box", "not overridden: the implementation of the class");
        check(labelled.sides()? == 3 && labelled.label()? == "box", "the arguments of the constructor");
        check(labelled.describe()? == "box: 1 units", "describe");
    }
    {
        // A constructor of a base class that only a derived class can call.
        let beam = Beam::derive_int32(Plank(10), 5)?;
        check(beam.call_length()? == 15, "a protected constructor, with its argument");
        check(beam.made_by()? == 1, "the constructor that was called");
        check(Beam::derive_void(Plank(0))?.made_by()? == 2, "the default one");
        check(Beam::derive_string(Plank(0), "four")?.call_length()? == 4, "the one of a text");
    }
    {
        let mut stage = Stage::derive_int32(Steps, 3)?;
        check(stage.run(Mode::ON)? == "[on1][on2][on3]@0", "a protected pure virtual method");
        check(stage.steps()? == 3, "steps");
    }
    check(alive() == 0, "closed");

    // -- A class derived from one that is not abstract, which has its own constructor ----------

    {
        let disc = Circle::derive(Disc, 1.0)?;
        check(disc.area()? == 103.0, "the base area");
        check(disc.describe()? == "disc: 103 units", "name() and area() are the overrides");
        check(disc.radius()? == 1.0, "a method of the class");
        // The overload that Circle hides still runs the one of Shape that the director overrides.
        check(disc.sum_double(1.5, 2.0)? == 3.5, "an overload of the base");
        check(Circle::derive(Quiet, 1.0)?.describe()? == "round: 3 units", "nothing overridden");
        // An object of the derived class is a `Shape` too.
        let shape = disc.into_base();
        check(shape.describe()? == "disc: 103 units", "as its base class");
    }
    check(alive() == 0, "closed");

    // -- The failure of an override is returned by the call that made C++ run it ----------------

    let calls = Arc::new(AtomicUsize::new(0));
    {
        let failing = Shape::derive_void(Failing { panic: false, calls: Arc::clone(&calls) })?;
        let error = failing.describe().expect_err("describe fails");
        check(error.kind() == ErrorKind::Exception, "the kind of the error");
        check(error.message().starts_with("no "), "the message of the error");
        // Both overrides fail; the one that C++ runs second does not run: the first failure is the
        // one that the call has.
        check(calls.load(Ordering::SeqCst) == 1, "the overrides after the failure do not run");
        // The next call is another one.
        calls.store(0, Ordering::SeqCst);
        check(failing.fixed()? == 7, "a call that does not run an override works");
        check(failing.area().is_err() && calls.load(Ordering::SeqCst) == 1, "each call has its own");
    }
    {
        let nested = Shape::derive_void(Nested(Arc::clone(&calls)))?;
        let error = nested.name().expect_err("an override that fails inside another");
        check(error.message() == "inner", "the error of the inner call");
    }
    {
        let shape = Shape::derive_void(NullMark)?;
        let error = shape.describe().expect_err("a NULL that the base call does not take");
        check(error.kind() == ErrorKind::NullArgument, "the base call refuses a NULL");
    }
    {
        // A panic of an override is raised again by the call, once C++ has returned.
        let failing = Shape::derive_void(Failing { panic: true, calls: Arc::clone(&calls) })?;
        let payload = catch_unwind(AssertUnwindSafe(|| failing.describe())).expect_err("panic");
        check(message(&*payload) == "no area", "the panic");
        // And the object is fine: it can be used again, and dropped.
        check(failing.fixed()? == 7, "after the panic");
    }
    check(alive() == 0, "closed");

    // -- Given to C++: C++ keeps the object, and so the value of Rust ---------------------------

    {
        let mut holder = Holder::new()?;
        let mut state = Square::new();
        state._live = Some(Live::new(&live));
        holder.put(Shape::derive_void(state)?)?;
        check(holder.describe()? == "sq:shape: 4 units", "its overrides run");
        check(alive() == 1 && live.load(Ordering::SeqCst) == 1, "C++ holds one");
        // Taking it back gives the object again, which is the same one.
        let back = holder.take()?.expect("a shape");
        check(back.describe()? == "sq:shape: 4 units", "the same C++ object");
        check(holder.empty()?, "taken");
        drop(back);
        check(alive() == 0 && live.load(Ordering::SeqCst) == 0, "dropped");
    }

    // -- Threads -------------------------------------------------------------------------------

    {
        let mut holder = Holder::new()?;
        holder.put(Shape::derive_void(Square::new())?)?;
        check(
            holder.describe_on_thread()? == "sq:shape: 4 units",
            "C++ calls the overrides from a thread of its own",
        );
        // An override that fails on a thread of C++ has no call to tell: it is dropped.
        let mut other = Holder::new()?;
        let calls = Arc::new(AtomicUsize::new(0));
        other.put(Shape::derive_void(Failing { panic: false, calls })?)?;
        check(other.describe_on_thread()? == ": 0 units", "the failure on that thread is lost");
        // A panic cannot unwind out of the thread of C++ either: it is caught, and dropped.
        let mut panicking = Holder::new()?;
        let calls = Arc::new(AtomicUsize::new(0));
        panicking.put(Shape::derive_void(Failing { panic: true, calls })?)?;
        check(
            panicking.describe_on_thread()? == "n: 0 units",
            "the panic on that thread is lost",
        );
    }
    check(alive() == 0, "closed");

    // (The counter of live objects of the C++ test class is not atomic: the objects are made and
    // destroyed one at a time, and the calls run together.)
    let gate = Arc::new(Mutex::new(()));
    let errors = Arc::new(Mutex::new(Vec::<String>::new()));
    let workers: Vec<_> = (0..6)
        .map(|number| {
            let gate = Arc::clone(&gate);
            let errors = Arc::clone(&errors);
            std::thread::spawn(move || {
                for turn in 0..100 {
                    let square = {
                        let _guard = gate.lock().unwrap();
                        Shape::derive_void(Square::new()).expect("derive")
                    };
                    if square.sum(number, turn).expect("sum") != number * turn {
                        errors.lock().unwrap().push(format!("sum {number} {turn}"));
                    }
                    if square.describe().expect("describe") != "sq:shape: 4 units" {
                        errors.lock().unwrap().push(format!("describe {number} {turn}"));
                    }
                    let _guard = gate.lock().unwrap();
                    drop(square);
                }
            })
        })
        .collect();
    for worker in workers {
        worker.join().expect("a worker");
    }
    check(errors.lock().unwrap().is_empty(), "threads");
    check(alive() == 0, "all dropped");

    println!("directors: Rust round trip OK");
    Ok(())
}
