#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the PDF manual, ``docs/bridgefex-manual.pdf``.

    python scripts/build_manual.py
    python scripts/build_manual.py --work /tmp/manual --output /tmp/manual.pdf

The manual is written in ``docs/manual/manual.md.j2``. What it shows of the tool is not typed:
this script runs it. It generates the bindings of the example library
(``docs/manual/example``) for every language, builds the library, builds and runs the program
of the example in Python, C#, Java (the foreign function API and JNI) and Rust, and breaks the
headers that the troubleshooting chapter breaks; the text of the manual gets the real output of
each command, the real generated files, and the reference of each language from the README (so
that both say the same). A command that does not do what the manual says it does fails the build.

It is a tool of the maintainers, not of the users, and needs what the bindings need: libclang,
a C++ compiler, Python, the .NET 8 SDK, a JDK 22 or later (JNI: any JDK with ``javac --release 8``),
and cargo; and for the document, pandoc 3 and node with playwright (the Chromium that prints the
PDF).
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import jinja2

ROOT = Path(__file__).resolve().parent.parent
MANUAL = ROOT / "docs" / "manual"
EXAMPLE = MANUAL / "example"
README = ROOT / "README.md"
REPOSITORY = "https://github.com/juanlumc1988/bridgefex"

MODULE = "shop"
HEADER = "catalog.h"
LANGUAGES = ("python", "csharp", "jvm", "jni", "rust")

# What the manual shows the reader to type, and what runs here: the same, with this machine's paths.
BRIDGEFEX = (
    "bridgefex --module shop --output out --lang python --lang csharp --lang jvm --lang jni "
    "--lang rust --annotations annotations.toml catalog.h"
)
COMPILE = (
    "g++ -std=c++17 -shared -fPIC -fvisibility=hidden -I out/c -iquote . "
    "out/c/*.cpp catalog.cpp -o libshop.so"
)
COMPILE_JNI = (
    'g++ -std=c++17 -shared -fPIC -fvisibility=hidden -I out/c -iquote . -I "$JAVA_HOME/include" '
    '-I "$JAVA_HOME/include/linux" out/c/*.cpp out/jni/shop/native/shop_jni.cpp catalog.cpp '
    "-o libshop-jni.so"
)

NOISE = re.compile(r"^(Picked up JAVA_TOOL_OPTIONS.*|\s*)$")


class BuildError(Exception):
    pass


@dataclasses.dataclass
class Run:
    """The output of a command that the manual shows."""

    command: str
    output: str


class Session:
    """The scratch directory of the examples, and the commands that run in it."""

    def __init__(self, work: Path) -> None:
        self.work = work
        self.env = {
            **os.environ,
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
            "DOTNET_NOLOGO": "1",
            "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
            "CARGO_NET_OFFLINE": "true",
            "LC_ALL": "C.UTF-8",
        }
        self.env.pop("SHOP_LIBRARY", None)
        self.env.pop("LD_LIBRARY_PATH", None)
        self.java_home = self._java_home()

    def _java_home(self) -> str:
        if os.environ.get("JAVA_HOME"):
            return os.environ["JAVA_HOME"]
        javac = shutil.which("javac")
        if javac is None:
            raise BuildError("javac is needed (a JDK 22 or later)")
        return str(Path(javac).resolve().parent.parent)

    def path(self, *parts: str) -> Path:
        return self.work.joinpath(*parts)

    def run(
        self,
        command: str | list[str],
        *,
        cwd: str = ".",
        shell_text: str | None = None,
        env: dict[str, str] | None = None,
        ok: bool = True,
        timeout: int = 900,
    ) -> Run:
        """Run a command in ``cwd`` (below the work directory). ``shell_text`` is what the manual
        shows (the command as the reader types it). The output is that of the command, without the
        noise of the tools, and with this machine's paths replaced."""
        shell = isinstance(command, str)
        completed = subprocess.run(
            command,
            shell=shell,
            cwd=self.path(cwd),
            env={**self.env, **(env or {})},
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
            executable="/bin/bash" if shell else None,
        )
        text = completed.stdout + completed.stderr
        text = text.replace(str(self.work), "/path/to/example").replace(
            self.java_home, "$JAVA_HOME"
        )
        lines = [line.rstrip() for line in text.splitlines() if not NOISE.match(line)]
        output = "\n".join(lines)
        shown = shell_text if shell_text is not None else (command if shell else " ".join(command))
        if (completed.returncode == 0) != ok:
            raise BuildError(
                f"{shown!r} {'failed' if ok else 'worked, and it should not'} "
                f"(exit {completed.returncode}):\n{text}"
            )
        return Run(str(shown), output)


def bridgefex(session: Session, arguments: str, *, cwd: str = ".", ok: bool = True) -> Run:
    command = f'"{sys.executable}" -m bridgefex {arguments}'
    return session.run(
        command, cwd=cwd, shell_text="bridgefex " + arguments, ok=ok, env={"PYTHONPATH": src_path()}
    )


def src_path() -> str:
    return str(ROOT / "src")


def prepare(session: Session) -> None:
    """The files of the example, as the reader has them."""
    work = session.work
    work.mkdir(parents=True, exist_ok=True)
    for name in ("catalog.h", "catalog.cpp", "annotations.toml", "main.py", "CMakeLists.txt"):
        shutil.copy(EXAMPLE / name, work / name)
    for directory, files in {
        "app-csharp": ("App.csproj", "Program.cs"),
        "app-java": ("Main.java",),
        "app-rust": ("Cargo.toml",),
    }.items():
        (work / directory).mkdir(exist_ok=True)
        for name in files:
            shutil.copy(EXAMPLE / name, work / directory / name)
    (work / "app-rust" / "src").mkdir(exist_ok=True)
    shutil.copy(EXAMPLE / "main.rs", work / "app-rust" / "src" / "main.rs")
    for name in ("unsupported.h", "pointers.h"):
        shutil.copy(EXAMPLE / "troubleshooting" / name, work / name)


@dataclasses.dataclass
class Captures:
    """Everything that the manual shows of a command, by name."""

    runs: dict[str, Run] = dataclasses.field(default_factory=dict)

    def add(self, name: str, run: Run) -> Run:
        self.runs[name] = run
        print(f"  {name}: ok", file=sys.stderr)
        return run


def compact_listing(files: list[str]) -> str:
    """The files of the output, with the files of the runtime of the Java bindings (the same in
    every project) on one line each directory."""
    lines: list[str] = []
    runtime: dict[str, int] = {}
    for name in files:
        directory, _, base = name.rpartition("/")
        if base.startswith("Bridgefex") and base.endswith(".java"):
            runtime[directory] = runtime.get(directory, 0) + 1
            if runtime[directory] == 1:
                lines.append(f"{directory}/Bridgefex*.java")
            continue
        lines.append(name)
    return "\n".join(
        f"{line}   ({runtime[line.rpartition('/')[0]]} files: the runtime)"
        if line.endswith("/Bridgefex*.java")
        else line
        for line in lines
    )


def java8() -> str:
    """The ``java`` that runs the JNI flavor: a Java 8 if the machine has one (the flavor is for it
    and it needs no flag), else the ``java`` of the path."""
    for candidate in sorted(Path("/usr/lib/jvm").glob("*8*/bin/java")):
        return str(candidate)
    return "java"


def capture(session: Session) -> Captures:
    got = Captures()
    prepare(session)
    env_lib = {"SHOP_LIBRARY": str(session.path("libshop.so"))}

    print("generating", file=sys.stderr)
    got.add("help", bridgefex(session, "--help"))
    got.add("version", bridgefex(session, "--version"))
    got.add("generate", bridgefex(session, BRIDGEFEX.removeprefix("bridgefex ")))
    out = session.path("out")
    listing = sorted(
        str(path.relative_to(session.work)) for path in out.rglob("*") if path.is_file()
    )
    got.add("listing", Run("find out -type f", compact_listing(listing)))

    print("building the library", file=sys.stderr)
    got.add("compile", session.run(COMPILE, shell_text=COMPILE))
    got.add(
        "compile_jni",
        session.run(
            COMPILE_JNI.replace('"$JAVA_HOME', '"' + session.java_home),
            shell_text=COMPILE_JNI,
        ),
    )

    got.add(
        "cmake",
        session.run(
            "cmake -S . -B build -G Ninja && cmake --build build",
            shell_text="cmake -S . -B build && cmake --build build",
        ),
    )
    if not session.path("build", "libshop.so").is_file():
        raise BuildError("the CMake project of the manual did not build build/libshop.so")

    print("python", file=sys.stderr)
    got.add(
        "python",
        session.run(
            "python main.py",
            env={"PYTHONPATH": "out/python"},
            shell_text="PYTHONPATH=out/python python main.py",
        ),
    )
    print("c#", file=sys.stderr)
    got.add(
        "csharp",
        session.run(
            "dotnet run --project app-csharp",
            env=env_lib,
            shell_text="SHOP_LIBRARY=$PWD/libshop.so dotnet run --project app-csharp",
        ),
    )
    print("java", file=sys.stderr)
    compile_java = (
        "mkdir -p classes && javac -d classes $(find out/jvm/shop/src/main/java -name '*.java') "
        "app-java/Main.java"
    )
    got.add("java_compile", session.run(compile_java, shell_text=compile_java))
    got.add(
        "java",
        session.run(
            "java --enable-native-access=ALL-UNNAMED -cp classes Main",
            env=env_lib,
            shell_text=(
                "SHOP_LIBRARY=$PWD/libshop.so java --enable-native-access=ALL-UNNAMED "
                "-cp classes Main"
            ),
        ),
    )
    print("jni", file=sys.stderr)
    jni_compile = (
        "mkdir -p classes-jni && javac --release 8 -d classes-jni "
        "$(find out/jni/shop/src/main/java -name '*.java') app-java/Main.java"
    )
    got.add("jni_compile", session.run(jni_compile, shell_text=jni_compile))
    got.add(
        "jni",
        session.run(
            f"{java8()} -Dshop.library=$PWD/libshop-jni.so -cp classes-jni Main",
            shell_text="java -Dshop.library=$PWD/libshop-jni.so -cp classes-jni Main",
        ),
    )
    print("rust", file=sys.stderr)
    got.add(
        "rust",
        session.run(
            "cargo run -q --offline",
            cwd="app-rust",
            env={"SHOP_LIB_DIR": str(session.work), "LD_LIBRARY_PATH": str(session.work)},
            shell_text="SHOP_LIB_DIR=$PWD/.. LD_LIBRARY_PATH=$PWD/.. cargo run",
        ),
    )

    print("what goes wrong", file=sys.stderr)
    got.add("unsupported", bridgefex(session, "--module bad --output bad unsupported.h", ok=False))
    got.add("pointers", bridgefex(session, "--module bad --output bad pointers.h", ok=False))
    got.add(
        "not_found_python",
        session.run(
            ["python", "-c", "import shop; from shop import catalog; catalog.Basket()"],
            env={"PYTHONPATH": "out/python"},
            ok=False,
            shell_text=(
                "PYTHONPATH=out/python python -c 'from shop import catalog; catalog.Basket()'"
            ),
        ),
    )
    got.add(
        "not_found_java",
        session.run(
            "java --enable-native-access=ALL-UNNAMED -cp classes Main",
            ok=False,
            shell_text="java --enable-native-access=ALL-UNNAMED -cp classes Main",
        ),
    )
    stale = session.path("stale")
    stale.mkdir()
    header = (EXAMPLE / "catalog.h").read_text(encoding="utf-8")
    (stale / "catalog.h").write_text(
        header.replace("}  // namespace shop", "std::int32_t version();\n\n}  // namespace shop"),
        encoding="utf-8",
    )
    implementation = (EXAMPLE / "catalog.cpp").read_text(encoding="utf-8")
    (stale / "catalog.cpp").write_text(
        implementation.replace(
            "}  // namespace shop", "std::int32_t version() { return 2; }\n\n}  // namespace shop"
        ),
        encoding="utf-8",
    )
    bridgefex(
        session,
        "--module shop --output out --lang none --annotations ../annotations.toml catalog.h",
        cwd="stale",
    )
    session.run(
        "g++ -std=c++17 -shared -fPIC -fvisibility=hidden -I out/c -iquote . out/c/*.cpp "
        "catalog.cpp -o ../libshop-stale.so",
        cwd="stale",
    )
    stale_command = (
        "SHOP_LIBRARY=$PWD/libshop-stale.so PYTHONPATH=out/python python -c "
        "'from shop import catalog; catalog.Basket()'"
    )
    got.add("stale", session.run(stale_command, ok=False, shell_text=stale_command))
    return got


# The text ---------------------------------------------------------------------------------------


def readme_section(heading: str) -> str:
    """The lines of a ``## heading`` section of the README, below the heading, with the links to
    files of the repository made absolute (the manual is not in the repository's tree)."""
    lines = README.read_text(encoding="utf-8").splitlines()
    try:
        start = lines.index(f"## {heading}") + 1
    except ValueError:
        raise BuildError(f"the README has no section '## {heading}'") from None
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    return absolute_links("\n".join(lines[start:end]).strip("\n"))


def readme_main(heading: str, sub: str) -> str:
    """A section of the README without its ``### sub`` subsection."""
    text = readme_section(heading)
    return text.split(f"### {sub}")[0].rstrip("\n")


def readme_sub(heading: str, sub: str) -> str:
    """The ``### sub`` subsection of a section of the README, without its heading."""
    text = readme_section(heading)
    marker = f"### {sub}"
    if marker not in text:
        raise BuildError(f"the README section '{heading}' has no '{marker}'")
    return text.split(marker, 1)[1].strip("\n")


def absolute_links(text: str) -> str:
    def fix(match: re.Match[str]) -> str:
        label, target = match.group(1), match.group(2)
        if target.startswith(("http://", "https://", "#", "mailto:")):
            return match.group(0)
        return f"[{label}]({REPOSITORY}/blob/main/{target})"

    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", fix, text)


def lines_between(
    text: str, first: str, last: str | None = None, *, count: int | None = None
) -> str:
    """The lines of ``text`` from the first one with ``first`` in it, to the one with ``last`` (or
    ``count`` lines)."""
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if first in line)
    except StopIteration:
        raise BuildError(f"'{first}' is not in the text") from None
    if last is not None:
        stop = next((i for i in range(start + 1, len(lines)) if last in lines[i]), len(lines) - 1)
        return "\n".join(lines[start : stop + 1])
    return "\n".join(lines[start : start + (count or 10)])


def render(session: Session, got: Captures) -> str:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(MANUAL),
        undefined=jinja2.StrictUndefined,
        # Pandoc's {#id} attributes are not comments.
        comment_start_string="<!--#",
        comment_end_string="#-->",
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        autoescape=False,
    )

    def work_file(name: str) -> str:
        return (session.work / name).read_text(encoding="utf-8").rstrip("\n")

    def excerpt(name: str, first: str, last: str | None = None, count: int | None = None) -> str:
        return lines_between(work_file(name), first, last, count=count)

    def cap(name: str) -> str:
        return got.runs[name].output

    def command(name: str) -> str:
        return got.runs[name].command

    env.globals.update(
        readme=readme_section,
        readme_main=readme_main,
        readme_sub=readme_sub,
        file=work_file,
        excerpt=excerpt,
        cap=cap,
        command=command,
        version=bridgefex_version(),
    )
    return env.get_template("manual.md.j2").render()


def bridgefex_version() -> str:
    return subprocess.run(
        [sys.executable, "-m", "bridgefex", "--version"],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PYTHONPATH": src_path()},
    ).stdout.split()[-1]


# The document -----------------------------------------------------------------------------------

PRINT = """
const { chromium } = require('playwright');
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  await page.goto('file://' + process.argv[2], { waitUntil: 'load' });
  await page.pdf({
    path: process.argv[3],
    format: 'A4',
    printBackground: true,
    displayHeaderFooter: true,
    headerTemplate: '<span></span>',
    footerTemplate:
      '<div style="font-size:8px; width:100%; padding:0 18mm; color:#667; display:flex; ' +
      'justify-content:space-between; font-family: Inter, sans-serif;">' +
      '<span>bridgefex manual</span>' +
      '<span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>',
    margin: { top: '18mm', bottom: '20mm', left: '18mm', right: '18mm' },
  });
  await browser.close();
})();
"""


def make_pdf(markdown: str, work: Path, output: Path) -> None:
    source = work / "manual.md"
    source.write_text(markdown, encoding="utf-8")
    html = work / "manual.html"
    subprocess.run(
        [
            "pandoc",
            str(source),
            "--from=markdown+smart-implicit_figures",
            "--to=html5",
            "--standalone",
            "--embed-resources",
            "--toc",
            "--toc-depth=2",
            "--number-sections",
            "--highlight-style=tango",
            f"--css={MANUAL / 'manual.css'}",
            "--metadata=title:bridgefex",
            "--metadata=subtitle:User manual",
            f"--metadata=version:{bridgefex_version()}",
            "--metadata=lang:en",
            "--template=" + str(MANUAL / "template.html"),
            "-o",
            str(html),
        ],
        check=True,
    )
    script = work / "print.js"
    script.write_text(PRINT, encoding="utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["node", str(script), str(html), str(output.resolve())], check=True, cwd=work)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--work", type=Path, help="scratch directory (default: a temporary one)")
    parser.add_argument(
        "--output", type=Path, default=ROOT / "docs" / "bridgefex-manual.pdf", help="the PDF"
    )
    parser.add_argument("--keep", action="store_true", help="do not delete the scratch directory")
    arguments = parser.parse_args()
    if arguments.work is not None:
        arguments.work.mkdir(parents=True, exist_ok=True)
        if any(arguments.work.iterdir()):
            parser.error(f"{arguments.work} is not empty")
        scratch = arguments.work
    else:
        scratch = Path(tempfile.mkdtemp(prefix="bridgefex-manual-"))
    try:
        session = Session(scratch)
        got = capture(session)
        markdown = render(session, got)
        make_pdf(markdown, scratch, arguments.output)
    except BuildError as error:
        print(f"build_manual: {error}", file=sys.stderr)
        return 1
    finally:
        if arguments.work is None and not arguments.keep:
            shutil.rmtree(scratch, ignore_errors=True)
    print(f"build_manual: wrote {arguments.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
