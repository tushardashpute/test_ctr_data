#!/bin/sh
# JDK only (17+): no Maven/Gradle or third-party libraries needed. Output goes to java-xml/out (git-ignored).
set -e
cd "$(dirname "$0")"
rm -rf out && mkdir out
javac -d out $(find src -name '*.java')
echo "built java-xml/out"
