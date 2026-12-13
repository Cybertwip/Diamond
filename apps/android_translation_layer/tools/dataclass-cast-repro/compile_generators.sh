#!/usr/bin/env bash
set -euo pipefail
# Run in a disposable scratch directory containing these receipt files,
# pre-downloaded archives 22.tar.gz and 23.tar.gz, and the checksum-pinned jars/.
sha256sum --check inputs.sha256
for v in 22 23; do
    mkdir "old-$v" "new-$v"
    tar -xzf "$v.tar.gz" -C "old-$v"
    cp -a "old-$v/." "new-$v"
    patch --directory="new-$v" --strip=1 --forward < "$v-cast-generator.patch"
done
compiler_cp="$(printf '%s:' "$PWD/jars/"*.jar)"
stdlib="$PWD/jars/kotlin-stdlib-1.9.24.jar"
parser="$PWD/jars/javaparser-core-3.14.9.jar"
for mode in old new; do
    for rev in 22 23; do
        name="$mode-$rev"
        java -cp "${compiler_cp%:}" org.jetbrains.kotlin.cli.jvm.K2JVMCompiler \
            -no-stdlib -no-reflect -jvm-target 1.8 \
            -classpath "$stdlib:$parser" -d "$name.jar" "$name/src"
        test "$(java -cp "$name.jar:$stdlib:$parser" com.android.codegen.MainKt --version)" = "1.0.$rev"
    done
done
