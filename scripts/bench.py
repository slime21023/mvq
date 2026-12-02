"""Measure mvq latency, peak memory and output size against PRD §4.1/§4.2.

Usage:
  python scripts/bench.py                 # benchmark `python -m mvq`
  python scripts/bench.py --bin dist/mvq   # benchmark a compiled binary
  python scripts/bench.py --bin dist/mvq --check   # fail if a target is missed
  python scripts/bench.py --bin dist/mvq --onefile # use the --onefile targets

Tokens are estimated as characters / 4 (no tokenizer dependency).
Latency targets apply to --standalone binaries; interpreted runs are informational.
"""

import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = 'xmlns="http://maven.apache.org/POM/4.0.0" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'

# PRD §4.1: the standalone single-file target is per platform, because cold
# start of the packaged runtime dominates it and is slower on macOS and Windows.
SINGLE_MS = 40 if sys.platform.startswith("linux") else 70
TOKENS = {"info_tok": 30, "search_tok": 40, "deps_json_tok": 350}
STANDALONE = {"single_ms": SINGLE_MS, "medium_ms": 80, "peak_rss_mb": 40, **TOKENS}
ONEFILE = {"single_ms": 350, "medium_ms": 400, "peak_rss_mb": 45, **TOKENS}


def dep_xml(g, a, v=None, scope=None):
    lines = [
        "    <dependency>",
        f"      <groupId>{g}</groupId>",
        f"      <artifactId>{a}</artifactId>",
    ]
    if v:
        lines.append(f"      <version>{v}</version>")
    if scope:
        lines.append(f"      <scope>{scope}</scope>")
    lines.append("    </dependency>")
    return lines


def standard_pom():
    """A realistic single-module POM padded to about 200 lines."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f"<project {NS}>",
        "  <modelVersion>4.0.0</modelVersion>",
        "  <!-- Demo service used for token benchmarks -->",
        "  <groupId>com.example</groupId>",
        "  <artifactId>demo-service</artifactId>",
        "  <version>1.0.0</version>",
        "  <packaging>jar</packaging>",
        "  <name>Demo Service</name>",
        "  <description>Benchmark fixture</description>",
        "  <properties>",
        "    <java.version>21</java.version>",
        "    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>",
    ]
    libs = [
        ("org.slf4j", "slf4j-api", "2.0.9"),
        ("com.auth0", "java-jwt", "4.4.0"),
        ("com.fasterxml.jackson.core", "jackson-databind", "2.17.2"),
        ("org.apache.commons", "commons-lang3", "3.14.0"),
        ("com.google.guava", "guava", "33.2.1-jre"),
        ("io.micrometer", "micrometer-core", "1.13.1"),
        ("org.postgresql", "postgresql", "42.7.3"),
        ("com.zaxxer", "HikariCP", "5.1.0"),
        ("org.flywaydb", "flyway-core", "10.15.0"),
        ("io.netty", "netty-all", "4.1.111.Final"),
        ("org.yaml", "snakeyaml", "2.2"),
        ("commons-io", "commons-io", "2.16.1"),
        ("org.jooq", "jooq", "3.19.10"),
        ("io.projectreactor", "reactor-core", "3.6.7"),
        ("com.squareup.okhttp3", "okhttp", "4.12.0"),
    ]
    for _, a, v in libs:
        lines.append(f"    <{a}.version>{v}</{a}.version>")
    lines.append("  </properties>")
    lines.append("  <dependencies>")
    for g, a, _ in libs:
        lines += dep_xml(g, a, f"${{{a}.version}}")
    for g, a, v in [
        ("org.junit.jupiter", "junit-jupiter", "5.10.2"),
        ("org.mockito", "mockito-core", "5.12.0"),
        ("org.assertj", "assertj-core", "3.26.0"),
    ]:
        lines += dep_xml(g, a, v, "test")
    lines.append("  </dependencies>")
    lines += ["  <build>", "    <plugins>"]
    while len(lines) < 194:
        n = len(lines)
        lines += [
            "      <plugin>",
            "        <groupId>org.apache.maven.plugins</groupId>",
            f"        <artifactId>maven-plugin-{n}</artifactId>",
            "        <version>3.0.0</version>",
            "      </plugin>",
        ]
    lines += ["    </plugins>", "  </build>", "</project>"]
    return "\n".join(lines) + "\n"


def medium_project(base, modules=20):
    """A parent with dependencyManagement and `modules` children."""
    mgmt = []
    for i in range(30):
        mgmt += dep_xml("org.lib", f"lib-{i}", f"${{lib{i}.version}}")
    props = "".join(f"<lib{i}.version>1.{i}.0</lib{i}.version>" for i in range(30))
    with open(os.path.join(base, "pom.xml"), "w", encoding="utf-8") as f:
        f.write(
            f"<project {NS}><modelVersion>4.0.0</modelVersion><groupId>com.app</groupId>"
            f"<artifactId>root</artifactId><version>1.0.0</version><packaging>pom</packaging>"
            f"<properties>{props}</properties><dependencyManagement><dependencies>"
            + "\n".join(mgmt)
            + "</dependencies></dependencyManagement></project>\n"
        )
    for m in range(modules):
        d = os.path.join(base, f"module-{m:02d}")
        os.makedirs(d)
        body = "\n".join(
            line for j in range(8) for line in dep_xml("org.lib", f"lib-{(m + j) % 30}")
        )
        with open(os.path.join(d, "pom.xml"), "w", encoding="utf-8") as f:
            f.write(
                f"<project {NS}><modelVersion>4.0.0</modelVersion>"
                f"<parent><groupId>com.app</groupId>"
                f"<artifactId>root</artifactId><version>1.0.0</version></parent>"
                f"<artifactId>module-{m:02d}</artifactId><dependencies>{body}</dependencies></project>\n"
            )


_win_peak_mb = 0.0


def _win_peak_rss(proc):
    """Peak working set of a finished child on Windows, in MB (handle still open)."""
    assert sys.platform == "win32"  # also tells type checkers that WinDLL exists
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    c = Counters()
    c.cb = ctypes.sizeof(c)
    psapi = ctypes.WinDLL("psapi")
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(Counters),
        wintypes.DWORD,
    ]
    if psapi.GetProcessMemoryInfo(int(proc._handle), ctypes.byref(c), c.cb):
        return c.PeakWorkingSetSize / (1024 * 1024)
    return 0.0


def run(cmd, args, runs):
    global _win_peak_mb
    times, out = [], ""
    for _ in range(runs):
        t = time.perf_counter()
        p = subprocess.Popen(
            cmd + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8"
        )
        stdout, stderr = p.communicate()
        times.append((time.perf_counter() - t) * 1000)
        if sys.platform == "win32":
            _win_peak_mb = max(_win_peak_mb, _win_peak_rss(p))
        if p.returncode != 0:
            sys.exit(f"command failed ({p.returncode}): {' '.join(args)}: {stderr.strip()}")
        out = stdout
    return statistics.median(times), out


def peak_rss_mb():
    if sys.platform == "win32":
        return _win_peak_mb or None
    import resource

    rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024


def main():
    args = sys.argv[1:]
    check = "--check" in args
    targets = ONEFILE if "--onefile" in args else STANDALONE
    runs = int(args[args.index("--runs") + 1]) if "--runs" in args else 15
    if "--bin" in args:
        cmd = [os.path.abspath(args[args.index("--bin") + 1])]
    else:
        cmd = [sys.executable, "-m", "mvq"]
    env_repo = tempfile.mkdtemp(prefix="mvq-bench-repo-")
    os.environ["MAVEN_REPO_LOCAL"] = env_repo
    tmp = tempfile.mkdtemp(prefix="mvq-bench-")
    try:
        single = os.path.join(tmp, "single")
        medium = os.path.join(tmp, "medium")
        os.makedirs(single)
        os.makedirs(medium)
        pom_text = standard_pom()
        with open(os.path.join(single, "pom.xml"), "w", encoding="utf-8") as f:
            f.write(pom_text)
        medium_project(medium)

        os.chdir(ROOT)
        results = {}
        results["single_ms"], info_out = run(cmd, ["info", "-p", single], runs)
        results["medium_ms"], _ = run(cmd, ["deps", "-p", medium], runs)
        _, search_out = run(cmd, ["search", "jwt", "-p", single], 1)
        _, deps_out = run(cmd, ["deps", "--json", "-p", single], 1)
        results["info_tok"] = len(info_out) / 4
        results["search_tok"] = len(search_out) / 4
        results["deps_json_tok"] = len(deps_out) / 4
        results["peak_rss_mb"] = peak_rss_mb()

        print(f"command: {' '.join(cmd)}  runs: {runs}")
        print(f"baseline pom: {pom_text.count(chr(10))} lines, ~{len(pom_text) / 4:.0f} tokens")
        failed = False
        for key, target in targets.items():
            value = results[key]
            if value is None:
                print(f"  {key:<14}     n/a")
                continue
            ok = value < target
            failed |= not ok
            print(f"  {key:<14}{value:>8.1f}  (target < {target})  {'ok' if ok else 'OVER'}")
        if check and failed:
            sys.exit(1)
    finally:
        shutil.rmtree(tmp, True)
        shutil.rmtree(env_repo, True)


if __name__ == "__main__":
    main()
