"""Command-line interface: argument parsing, the four commands, output and exit codes."""

import os
import sys

from .resolve import Project, ProjectError

HELP = """\
Usage: {prog} <command> [query] [options]
Commands:
  info              Modules as groupId:artifactId:version (pom path)
  deps [keyword]    Direct dependencies per module
  search <keyword>  Only modules with dependencies matching keyword
  props [keyword]   Effective properties per module (incl. inherited)
Options:
  -p, --path PATH   pom.xml or project directory (default: .)
  --json            Compact single-line JSON output
  --no-m2           Do not read the local Maven repository
  -h, --help        Show this help
"""

COMMANDS = ("info", "deps", "search", "props")


class UsageError(Exception):
    pass


class Options:
    __slots__ = ("command", "query", "path", "json", "use_m2")

    def __init__(self):
        self.command = None
        self.query = None
        self.path = "."
        self.json = False
        self.use_m2 = True


def parse_args(argv):
    """Parse argv into Options, or return None when help was requested."""
    opts = Options()
    positional = []
    args = iter(argv)
    for arg in args:
        if arg in ("-h", "--help"):
            return None
        if arg in ("-p", "--path"):
            value = next(args, None)
            if value is None:
                raise UsageError(f"Missing value for {arg}")
            opts.path = value
        elif arg.startswith("--path="):
            opts.path = arg[len("--path="):]
        elif arg == "--json":
            opts.json = True
        elif arg == "--no-m2":
            opts.use_m2 = False
        elif arg.startswith("-") and arg != "-":
            raise UsageError(f"Unknown option: {arg}")
        else:
            positional.append(arg)

    if not positional:
        raise UsageError("Missing command (see -h)")
    opts.command = positional[0]
    if opts.command not in COMMANDS:
        raise UsageError(f"Unknown command: {opts.command} (see -h)")
    max_args = 1 if opts.command == "info" else 2
    if len(positional) > max_args:
        raise UsageError(f"Unexpected argument: {positional[max_args]}")
    if len(positional) == 2:
        opts.query = positional[1]
    if opts.command == "search" and not opts.query:
        raise UsageError("search requires a keyword")
    if not opts.path:
        raise UsageError("Empty --path")
    return opts


def cmd_info(project, query):
    data, lines = [], []
    for m in project.models:
        coord = f"{m.group or '?'}:{m.artifact or '?'}:{m.version or '?'}"
        data.append({"mod": coord, "file": m.rel})
        lines.append(f"{coord} ({m.rel})")
    return data, lines


def cmd_deps(project, query):
    needle = query.lower() if query else None
    data, lines = [], []
    for m in project.models:
        deps = m.dependencies()
        if needle:
            deps = [d for d in deps if d.matches(needle)]
        if not deps:
            continue
        data.append({"mod": m.name, "deps": [f"{d.coord}:{d.tag}" for d in deps]})
        lines.append(f"[{m.name}]")
        lines.extend(f"  {d.coord} ({d.tag})" for d in deps)
    return data, lines


def cmd_props(project, query):
    needle = query.lower() if query else None
    data, lines = [], []
    for m in project.models:
        props = m.properties(needle)
        if not props:
            continue
        data.append({"mod": m.name, "props": dict(props)})
        lines.append(f"[{m.name}] " + ", ".join(f"{k}={v}" for k, v in props))
    return data, lines


HANDLERS = {"info": cmd_info, "deps": cmd_deps, "search": cmd_deps, "props": cmd_props}


def _one_line(text):
    return " ".join(str(text).split())


def run(opts, out, err):
    def warn(msg):
        err.write(_one_line(msg) + "\n")

    try:
        project = Project(opts.path, use_m2=opts.use_m2, warn=warn)
    except ProjectError as e:
        err.write(f"Error: {e}: {opts.path}\n")
        return 1
    if project.found == 0:
        err.write(f"Error: No pom.xml found in {opts.path}\n")
        return 1
    if not project.models:
        err.write("Error: All pom.xml files failed to parse\n")
        return 2

    data, lines = HANDLERS[opts.command](project, opts.query)
    if opts.json:
        import json
        out.write(json.dumps(data, separators=(",", ":"), ensure_ascii=False) + "\n")
    elif lines:
        out.write("\n".join(lines) + "\n")
    return 0


def _prog():
    name = os.path.splitext(os.path.basename(sys.argv[0] or ""))[0]
    return "mvq" if name in ("", "__main__", "python", "-c") else name


def main(argv=None):
    """Entry point. Returns the process exit code; never prints a traceback."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    out, err = sys.stdout, sys.stderr
    try:
        opts = parse_args(sys.argv[1:] if argv is None else argv)
        if opts is None:
            out.write(HELP.format(prog=_prog()))
            return 0
        return run(opts, out, err)
    except UsageError as e:
        err.write(f"Error: {e}\n")
        return 1
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
    except Exception as e:  # last resort: keep stderr to a single line
        err.write(f"Error: {type(e).__name__}: {_one_line(e)}\n")
        return 1
