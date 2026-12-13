# Standalone AOSP DataClass regen receipt

Base Diamond commit: 68bd3dac484d3ae9c9d2dfb04ffb674597ec6c07. Normal firmware builds still use the checked-in Java files; this optional developer repro changes no build dependencies and bundles no compiler or jars.

Official AOSP Gitiles source archives (save as listed):

- 22.tar.gz: [frameworks/base 59716789f48d5c572c5e2dea7b8f4e21894a7002, tools/codegen](https://android.googlesource.com/platform/frameworks/base/+archive/59716789f48d5c572c5e2dea7b8f4e21894a7002/tools/codegen.tar.gz)
- 23.tar.gz: [frameworks/base 5ee95d208d5a496ac60f9a3e89cea622ebe1ab2b, tools/codegen](https://android.googlesource.com/platform/frameworks/base/+archive/5ee95d208d5a496ac60f9a3e89cea622ebe1ab2b/tools/codegen.tar.gz)

For this independent run the archived generator sources were compiled locally with OpenJDK 21, Kotlin compiler-embeddable 1.9.24, and upstream JavaParser 3.14.9. This is not an assertion that Android’s historical compiler binaries were byte-identical; exact reproduction is checked against the source tokens in Diamond. The pinned host-only JARs in inputs.sha256 come from Maven Central: group org.jetbrains.kotlin (all kotlin-*), org.jetbrains.intellij.deps (trove4j), org.jetbrains (annotations), and com.github.javaparser (javaparser-core); artifact/version are in each filename. Store them under jars/ in the scratch directory, or reuse identical pre-downloaded jars. No checkout of AOSP or a dependency repository is needed.

From the scratch directory with this receipt, both archives, and the jars:

    bash compile_generators.sh
    python3 verify_and_project.py /path/to/unchanged/Diamond "$PWD" /path/to/separate/result

The script checks the exact input git blobs, verifies the unmodified generator matches the old Java token stream, checks every candidate delta is a cast deletion in the generated region immediately before a known typed Parcel read, and verifies the projected Java tokens exactly match fresh patched generator output. Formatting and old generation timestamps are preserved by projection; upstream indentation/separator normalization happens solely in temporary input copies. A mismatched blob, changed token other than one of the approved casts, or different cast count is a hard failure. Existing repository files are never overwritten by the script. The switch is opt-in for seven explicitly audited files; do not apply it globally to raw or mismatched Parcelable creators.

ApkChecksum and FillRequest intentionally stay unchanged:
- ApkChecksum: the unmodified v1.0.23 tool drops the installer-certificate presence flag and the matching payload/null guards. This would alter parcel encoding.
- FillRequest: the unmodified v1.0.23 tool omits the typed FillContext.class argument to readParcelableList and drops FlaggedApi from generated input metadata.
