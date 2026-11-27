#!/usr/bin/env python3
"""Generate clean starter projects when the user has no source repository yet.

These are bootstraps, not claims of production functionality. Device-ready
kernels/ROMs still require the relevant vendor/device sources.
"""
from __future__ import annotations
import argparse, json, re
from pathlib import Path

def write(root: Path, name: str, data: str):
    path=root/name
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(data,encoding="utf-8")
    if name.endswith(".sh"):
        path.chmod(path.stat().st_mode | 0o111)
    return path

def android_app(root: Path, brief: str, app_name: str):
    write(root,"settings.gradle.kts",'''pluginManagement { repositories { google(); mavenCentral(); gradlePluginPortal() } }
dependencyResolutionManagement { repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS); repositories { google(); mavenCentral() } }
rootProject.name = "JarvisGeneratedApp"
include(":app")
''')
    write(root,"build.gradle.kts",'''plugins {
    id("com.android.application") version "8.9.1" apply false
}
''')
    write(root,"gradle.properties",'''org.gradle.jvmargs=-Xmx3g -Dfile.encoding=UTF-8
android.useAndroidX=true
kotlin.code.style=official
''')
    write(root,"app/build.gradle.kts",'''plugins { id("com.android.application") }
android {
    namespace = "dev.jarvis.generated"
    compileSdk = 36
    defaultConfig {
        applicationId = "dev.jarvis.generated"
        minSdk = 23
        targetSdk = 35
        versionCode = 1
        versionName = "1.0.0"
    }
}
''')
    write(root,"app/src/main/AndroidManifest.xml",f'''<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application android:label="{app_name}" android:theme="@android:style/Theme.Material.Light.NoActionBar" android:allowBackup="false">
        <activity android:name=".MainActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
''')
    write(root,"app/src/main/java/dev/jarvis/generated/MainActivity.java",'''package dev.jarvis.generated;

import android.app.Activity;
import android.os.Bundle;
import android.view.Gravity;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Minimal, buildable Android starter. */
public final class MainActivity extends Activity {
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setGravity(Gravity.CENTER);
        layout.setPadding(32, 32, 32, 32);
        TextView title = new TextView(this);
        title.setText("Jarvis Generated App");
        title.setTextSize(28);
        TextView detail = new TextView(this);
        detail.setText("Starter screen. Replace it with the approved project features.");
        detail.setTextSize(16);
        layout.addView(title);
        layout.addView(detail);
        setContentView(layout);
    }
}
''')
    write(root,"PROJECT-BRIEF.md","# Project brief\n\n"+(brief.strip() or "No brief supplied. This is a minimal Android starter.")+"\n")
    write(root,"README.md",f"""# {app_name}

Generated from a blank Android project scaffold by Jarvis.

- Java Android Activity
- Gradle Kotlin DSL
- Android SDK 36 / minimum SDK 23
- Debug APK build

This is a starter application, not a finished implementation of every feature in the brief. The brief is preserved in PROJECT-BRIEF.md.
""")

def module_zip(root: Path, brief: str, module_id: str):
    write(root,"module.prop",f'''id={module_id}
name=Jarvis Generated Module
version=1.0.0
versionCode=1
author=Jarvis
description=Starter module generated from a blank project
''')
    write(root,"customize.sh",'''#!/system/bin/sh
ui_print "Installing Jarvis starter module"
ui_print "No system files are modified by this starter."
''')
    write(root,"service.sh",'''#!/system/bin/sh
# Late-start service placeholder. Add only reviewed, device-compatible actions.
exit 0
''')
    write(root,"post-fs-data.sh",'''#!/system/bin/sh
# Early boot placeholder. Intentionally performs no actions.
exit 0
''')
    write(root,"uninstall.sh",'''#!/system/bin/sh
# Cleanup placeholder. Add cleanup only for files created by this module.
exit 0
''')
    write(root,"PROJECT-BRIEF.md","# Project brief\n\n"+(brief.strip() or "No brief supplied.")+"\n")
    write(root,"README.md",'''# Jarvis module starter

A minimal script-based module ZIP project. The hooks are intentionally inert.
It does not disable security controls, alter boot images, or write to partitions.
Review and implement behaviour before installing on a device.
''')

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--task",required=True,choices=["android-app","module-zip"])
    ap.add_argument("--brief",default="")
    ap.add_argument("--app-name",default="Jarvis Generated App")
    ap.add_argument("--module-id",default="jarvis_generated")
    ap.add_argument("--output",required=True)
    a=ap.parse_args()
    root=Path(a.output).resolve()
    root.mkdir(parents=True,exist_ok=True)
    if a.task=="android-app":
        if not re.fullmatch(r"[A-Za-z0-9 ._-]{1,60}",a.app_name):
            raise SystemExit("App name must be 1-60 simple characters.")
        android_app(root,a.brief,a.app_name)
    else:
        if not re.fullmatch(r"[a-zA-Z0-9._-]{3,80}",a.module_id):
            raise SystemExit("Module ID must use letters, numbers, dot, underscore or hyphen.")
        module_zip(root,a.brief,a.module_id)
    metadata={"source_mode":"generated-from-zero","task":a.task,"starter_files":[str(p.relative_to(root)) for p in sorted(root.rglob("*")) if p.is_file()],"brief_saved":bool(a.brief.strip())}
    (root/"jarvis-scaffold.json").write_text(json.dumps(metadata,indent=2),encoding="utf-8")
    print(json.dumps(metadata,indent=2))
if __name__=="__main__":
    main()
