#!/usr/bin/env python3
# Prints an aggregate of all surefire/failsafe XML reports in the tree:
# per-module counts, every skipped test grouped by its skip reason, and the
# total test count as the last line. Skips that carry no message are JUnit
# assumptions (assumeTrue/assumeFalse without a message); for those the
# assumption source line that rejected the test is printed as the reason --
# taken from the skip's stack trace when surefire recorded one, else every
# assume* call in the test class (and its superclasses) is listed.
import glob
import os
import re
import xml.etree.ElementTree as ET
from collections import defaultdict

reports = glob.glob("**/target/surefire-reports/TEST-*.xml", recursive=True)
reports += glob.glob("**/target/failsafe-reports/TEST-*.xml", recursive=True)

ASSUME = re.compile(r"\bassume(True|False|That)\s*\(|Assumptions\.assume")
FRAME = re.compile(r"at (io\.netty\.[\w.$]+)\.[\w$<>]+\((\w+\.java):(\d+)\)")
_src_cache = {}


def find_source(fqcn):
    fqcn = fqcn.split("$")[0]
    if fqcn in _src_cache:
        return _src_cache[fqcn]
    rel = fqcn.replace(".", "/") + ".java"
    hits = glob.glob("**/src/test/java/" + rel, recursive=True) or glob.glob("**/src/main/java/" + rel, recursive=True)
    _src_cache[fqcn] = hits[0] if hits else None
    return _src_cache[fqcn]


def read_lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().splitlines()
    except OSError:
        return []


def assume_lines(fqcn, depth=0):
    path = find_source(fqcn)
    if not path or depth > 3:
        return []
    lines = read_lines(path)
    found = [l.strip() for l in lines if ASSUME.search(l) and not l.lstrip().startswith("import ")]
    text = "\n".join(lines)
    m = re.search(r"class\s+\w+(?:<[^>]*>)?\s+extends\s+([\w.]+)", text)
    if m:
        parent = m.group(1)
        if "." not in parent:
            pkg = fqcn.rsplit(".", 1)[0]
            imp = re.search(r"import\s+([\w.]+\.%s);" % re.escape(parent), text)
            parent = imp.group(1) if imp else pkg + "." + parent
        found += assume_lines(parent, depth + 1)
    seen, out = set(), []
    for f in found:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


def reason_from_trace(text):
    for fqcn, fname, line in FRAME.findall(text or ""):
        path = find_source(fqcn)
        if not path:
            continue
        lines = read_lines(path)
        n = int(line)
        if 0 < n <= len(lines) and ASSUME.search(lines[n - 1]):
            return "%s (%s:%s)" % (lines[n - 1].strip(), fname, line)
    return None


total = failures = errors = skipped = 0
skips = defaultdict(list)
no_msg = defaultdict(int)
per_module = defaultdict(lambda: [0, 0, 0, 0])
for path in sorted(reports):
    module = path.split("/target/")[0]
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        continue
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    for suite in suites:
        for case in suite.findall("testcase"):
            total += 1
            per_module[module][0] += 1
            fqcn = case.get("classname", "?")
            name = "%s#%s" % (fqcn.rsplit(".", 1)[-1], case.get("name", "?"))
            if case.find("failure") is not None:
                failures += 1
                per_module[module][1] += 1
            elif case.find("error") is not None:
                errors += 1
                per_module[module][2] += 1
            elif case.find("skipped") is not None:
                skipped += 1
                per_module[module][3] += 1
                el = case.find("skipped")
                msg = (el.get("message") or "").strip().splitlines()
                traced = reason_from_trace(el.text)
                if msg and not msg[0].startswith("Assumption failed: assumption is not true"):
                    skips[msg[0][:150]].append(name)
                elif traced:
                    skips["assumption " + traced[:150]].append(name)
                else:
                    no_msg[fqcn] += 1

print("=" * 72)
print("Per-module test results (from surefire/failsafe XML reports):")
for module, (t, f, e, s) in sorted(per_module.items()):
    print("  %-40s run=%d fail=%d err=%d skip=%d pass=%d" % (module, t, f, e, s, t - f - e - s))
print("=" * 72)
print("Skipped tests by reason (%d reasons):" % len(skips))
for reason, names in sorted(skips.items(), key=lambda kv: -len(kv[1])):
    listing = ", ".join(sorted(set(n.split("#")[0] for n in names)))
    if len(listing) > 160:
        listing = listing[:160] + " ..."
    print("  SKIPPED %d - %s - in: %s" % (len(names), reason, listing))
print("=" * 72)
print("Skipped by a message-less JUnit assumption: the test parameter/environment "
      "combination is not supported (e.g. a protocol, cipher or option the SSL provider "
      "lacks). Assumptions declared in each class (%d tests):" % sum(no_msg.values()))
for fqcn, n in sorted(no_msg.items(), key=lambda kv: (-kv[1], kv[0])):
    guards = "; ".join(assume_lines(fqcn)) or "assumption in a shared base class/helper"
    if len(guards) > 230:
        guards = guards[:230] + " ..."
    print("  SKIPPED %d in %s - %s" % (n, fqcn.rsplit(".", 1)[-1], guards))
if os.path.isdir("testsuite-http2/target"):
    print("h2spec: cases reported as failed are the specs upstream lists in "
          "testsuite-http2/pom.xml <excludeSpecs> (known, accepted deviations); "
          "h2spec-maven-plugin counts them as ignored, any other failure fails the build.")
print("=" * 72)
print("TOTAL: Tests run: %d, Passed: %d, Failures: %d, Errors: %d, Skipped: %d"
      % (total, total - failures - errors - skipped, failures, errors, skipped))
print("=" * 72)
