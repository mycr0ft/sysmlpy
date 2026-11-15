# Contributing

Bug reports are welcome and the fastest way to get a defect fixed. One rule
applies to everything that lands in this repository, and it is not negotiable:

**No artifact in this repository may identify a program, a sponsor, a site, a
customer, or a colleague.** The repository is public and permanent. A model's
content is not the only thing that can disclose: file names, directory names,
package names, test names, docstrings, changelog entries and commit messages
all disclose too, and git history keeps them after the working tree is tidied.

## Repro artifacts

Every SysML model, export, or fragment that arrives from a real program goes
through `sysml-obfuscate` before it is committed:

    python3 /path/to/sysml-obfuscate/sysml_obfuscate.py repro.sysml -o tests/fixtures/report_YYYY_MM/Repro.sysml

The obfuscator replaces element names, documentation and quantity values while
preserving structure, so the defect being reported survives and the program
does not. Structural relationships are what a fix needs; domain vocabulary is
not.

If an obfuscated file cannot reproduce the defect, say so in the issue rather
than committing the original. A defect that cannot be reduced to a shareable
form is reported in prose, with the diagnostic text quoted and the model
described structurally.

## Language to avoid

These have all appeared in this repository and each one was a mistake:

- a program or platform name, even one whose existence is public
- a sponsor or laboratory name
- a site, command, or squadron
- a colleague's name in a file name or path
- "against <program> models", "the <program> shape", "the <sponsor> report"

Prefer: "a deployed SysML v2 model set", "the deployed `EthernetInterface`
shape", "the bug report of 2026-11-09".

## Before pushing

    git grep -inE 'navy|naval|program|sponsor|laboratory|customer' -- . ':!*.jar'

Run it over the tree you are about to commit and over untracked files
(`git status --porcelain`). Most matches are innocent words; the point is that
you looked. If a match is legitimate — a public upstream project's own name,
for instance — leave it, but know why it is there.
