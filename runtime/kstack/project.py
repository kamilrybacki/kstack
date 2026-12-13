"""Discover trusted project capabilities without evaluating package scripts."""

import json
import subprocess

from kstack_core.package import read, require

TOOLS = {
    "vitest": "vitest/vitest.mjs",
    "eslint": "eslint/bin/eslint.js",
    "prettier": "prettier/bin/prettier.cjs",
    "typescript": "typescript/lib/typescript.js",
}


def discover(root):
    package = root / "package.json"
    if not package.exists():
        require((root / "pyproject.toml").is_file(), "unrecognized project")
        return {
            "language": "python",
            "checks": ["syntax"] + (["pytest"] if (root / "tests").is_dir() else []),
        }
    data = read(package)
    deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
    require(
        "typescript" in deps or (root / "tsconfig.json").is_file(),
        "no TypeScript project",
    )
    checks = ["syntax"]
    for tool in ("vitest", "eslint", "prettier"):
        if (
            tool in deps
            or any(root.glob(tool + ".config.*"))
            or any(root.glob("." + tool + "rc*"))
            or any(tool in v.split() for v in data.get("scripts", {}).values())
        ):
            checks.append(tool)
    missing = [
        t
        for t in ["typescript", *checks[1:]]
        if not (root / "node_modules" / TOOLS[t]).is_file()
    ]
    return {"language": "typescript", "checks": checks, "missing": missing}


def syntax(candidate, project):
    js = """const ts=require(process.argv[1]),fs=require('fs');
const files=process.argv.slice(2);
if (!files.length) process.exit(4);
for(const file of files) {
 const result=ts.transpileModule(fs.readFileSync(file,'utf8'),{
 fileName:file,reportDiagnostics:true,compilerOptions:{target:ts.ScriptTarget.ESNext,jsx:ts.JsxEmit.Preserve}});
 for(const d of result.diagnostics||[]) if(d.category===ts.DiagnosticCategory.Error){
 console.error(file,ts.flattenDiagnosticMessageText(d.messageText,' ')); process.exitCode=1; }
}"""
    paths = [
        str(p)
        for p in candidate.rglob("*")
        if p.suffix in (".ts", ".tsx") and "node_modules" not in p.parts
    ]
    return [
        "node",
        "-e",
        js,
        str(project / "node_modules" / TOOLS["typescript"]),
        *paths,
    ]


def check(tool, project, work, paths):
    args = {
        "vitest": [
            "run",
            "--maxWorkers=2",
            "--reporter=json",
            *[p for p in paths if ".test." in p],
        ],
        "eslint": paths,
        "prettier": ["--check", *paths],
    }
    try:
        p = subprocess.run(
            ["node", project / "node_modules" / TOOLS[tool], *args[tool]],
            cwd=work,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        if tool == "vitest" and p.returncode == 0:
            try:
                report = json.loads(p.stdout)
                require(
                    report["numPassedTests"] > 0 and report["numFailedTests"] == 0,
                    "empty test run",
                )
            except (ValueError, TypeError, KeyError):
                return None, "unverified Vitest result"
        return p.returncode, (p.stdout + p.stderr)[-6000:]
    except (OSError, subprocess.TimeoutExpired):
        return None, "unavailable"
