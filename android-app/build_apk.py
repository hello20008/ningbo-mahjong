#!/usr/bin/env python3
"""Build and sign the Ningbo Mahjong Android APK without Gradle.

Pipeline (only aapt2 / javac / d8 / zipalign / apksigner are needed):
  1. sync assets/ningbo-mahjong.html from ../ningbo-mahjong.html
  2. aapt2 compile + link (includes assets/, generates R.java)
  3. javac (Java 8 bytecode) -> d8 -> classes.dex
  4. add classes.dex to the APK, zipalign, sign with a local keystore
  5. verify signature + badging

Usage:
  python build_apk.py [--html ../ningbo-mahjong.html] [--sdk C:/Users/Administrator/Android/Sdk]
                      [--jdk "D:/Program Files/Java/jdk-17"] [--out ../ningbo-mahjong.apk]
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = "com.ningbo.mahjong"


def run(cmd, **kw):
    print(">", " ".join(str(c) for c in cmd[:6]), "..." if len(cmd) > 6 else "")
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)
    out = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0:
        print(out[-4000:])
        raise SystemExit("command failed (%d): %s" % (r.returncode, cmd[0]))
    if out.strip():
        print(out.strip()[-1200:])
    return r


def find_tools(sdk):
    cands_bt = [os.path.join(sdk, "android-14")] + sorted(glob.glob(os.path.join(sdk, "build-tools", "*")))
    bt = next((d for d in cands_bt if os.path.isfile(os.path.join(d, "aapt2.exe")) or os.path.isfile(os.path.join(d, "aapt2"))), None)
    cands_plat = [os.path.join(sdk, "android-34")] + sorted(glob.glob(os.path.join(sdk, "platforms", "android-*")))
    plat = next((d for d in cands_plat if os.path.isfile(os.path.join(d, "android.jar"))), None)
    if not bt or not plat:
        raise SystemExit("Android build-tools/platform not found under %s (need aapt2 + android.jar)" % sdk)
    return bt, os.path.join(plat, "android.jar")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", default=os.path.join(HERE, "..", "ningbo-mahjong.html"))
    ap.add_argument("--sdk", default=os.environ.get("ANDROID_SDK", "C:/Users/Administrator/Android/Sdk"))
    ap.add_argument("--jdk", default=os.environ.get("BUILD_JDK", "D:/Program Files/Java/jdk-17"))
    ap.add_argument("--out", default=os.path.join(HERE, "..", "ningbo-mahjong.apk"))
    ap.add_argument("--skip-sync", action="store_true")
    args = ap.parse_args()

    bt, android_jar = find_tools(args.sdk)
    java = os.path.join(args.jdk, "bin", "java.exe")
    javac = os.path.join(args.jdk, "bin", "javac.exe")
    keytool = os.path.join(args.jdk, "bin", "keytool.exe")
    exe = ".exe" if os.name == "nt" else ""
    aapt2 = os.path.join(bt, "aapt2" + exe)
    zipalign = os.path.join(bt, "zipalign" + exe)
    d8_jar = os.path.join(bt, "lib", "d8.jar")
    apksigner_jar = os.path.join(bt, "lib", "apksigner.jar")
    for p in (java, javac, keytool, aapt2, zipalign, d8_jar, apksigner_jar, android_jar):
        if not os.path.isfile(p):
            raise SystemExit("missing tool: " + p)

    if not args.skip_sync:
        src = os.path.abspath(args.html)
        dst = os.path.join(HERE, "assets", "ningbo-mahjong.html")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        print("asset synced: %.2f MB" % (os.path.getsize(dst) / 1e6))

    build = os.path.join(HERE, "build")
    if os.path.isdir(build):
        shutil.rmtree(build)
    for d in ("gen", "classes", "dex"):
        os.makedirs(os.path.join(build, d), exist_ok=True)

    res_zip = os.path.join(build, "res.zip")
    run([aapt2, "compile", "--dir", os.path.join(HERE, "res"), "-o", res_zip])

    base_apk = os.path.join(build, "base.apk")
    run([aapt2, "link", "-o", base_apk, "-I", android_jar,
         "--manifest", os.path.join(HERE, "AndroidManifest.xml"),
         "--java", os.path.join(build, "gen"),
         "--min-sdk-version", "24", "--target-sdk-version", "34",
         "--version-code", "2", "--version-name", "1.1",
         "-A", os.path.join(HERE, "assets"),
         "--auto-add-overlay", res_zip])

    rjava = os.path.join(build, "gen", "com", "ningbo", "mahjong", "R.java")
    activity = os.path.join(HERE, "java", "com", "ningbo", "mahjong", "MainActivity.java")
    run([javac, "-source", "8", "-target", "8", "-encoding", "UTF-8",
         "-bootclasspath", android_jar, "-classpath", android_jar,
         "-d", os.path.join(build, "classes"), rjava, activity])

    cls = sorted(glob.glob(os.path.join(build, "classes", "com", "ningbo", "mahjong", "*.class")))
    run([java, "-cp", d8_jar, "com.android.tools.r8.D8", "--release",
         "--lib", android_jar, "--min-api", "24",
         "--output", os.path.join(build, "dex")] + cls)

    unaligned = os.path.join(build, "unaligned.apk")
    shutil.copyfile(base_apk, unaligned)
    with zipfile.ZipFile(unaligned, "a", zipfile.ZIP_DEFLATED) as z:
        z.write(os.path.join(build, "dex", "classes.dex"), "classes.dex")

    aligned = os.path.join(build, "aligned.apk")
    run([zipalign, "-p", "-f", "4", unaligned, aligned])

    ks = os.path.join(HERE, "ningbo.keystore")
    if not os.path.isfile(ks):
        run([keytool, "-genkeypair", "-keystore", ks, "-alias", "ningbo",
             "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
             "-storepass", "ningbo123", "-keypass", "ningbo123",
             "-dname", "CN=Ningbo Mahjong, O=Personal, C=CN"])

    out_apk = os.path.abspath(args.out)
    run([java, "-jar", apksigner_jar, "sign", "--ks", ks, "--ks-key-alias", "ningbo",
         "--ks-pass", "pass:ningbo123", "--key-pass", "pass:ningbo123",
         "--out", out_apk, aligned])
    run([java, "-jar", apksigner_jar, "verify", "--print-certs", out_apk])
    run([aapt2, "dump", "badging", out_apk], )
    print("\nAPK:", out_apk, "%.2f MB" % (os.path.getsize(out_apk) / 1e6))


if __name__ == "__main__":
    main()
