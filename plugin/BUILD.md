# Building PiScaleMC Plugin (Java 21 + Gradle)

PiScaleMC targets **Java 21** and **Paper / Folia 1.21.4** (`io.papermc.paper:paper-api:1.21.4-R0.1-SNAPSHOT`) with `folia-supported: true`.

Output JAR: `plugin/build/libs/PiScaleMC-0.1.0-SNAPSHOT.jar`

---

## Option 1: Raspberry Pi 5 (ARM64, Raspberry Pi OS / Debian Bookworm 64-bit)

> **Warning:** Do **NOT** run `sudo apt install gradle` on Raspberry Pi OS / Debian / Ubuntu — the distro package is often Gradle `4.4.1`, which crashes on Kotlin DSL (`build.gradle.kts`) and Java 21. Always install Gradle `8.10.2` directly as shown below.

```bash
sudo apt-get update
sudo apt-get install -y openjdk-21-jdk-headless git

cd /path/to/piscalemc/plugin
java -version   # verify 21.x

# If gradle is not installed, use the wrapper or install gradle / SDKMAN:
curl -sL "https://services.gradle.org/distributions/gradle-8.10.2-bin.zip" -o /tmp/gradle.zip
sudo unzip -q -d /opt /tmp/gradle.zip
export PATH="/opt/gradle-8.10.2/bin:$PATH"

gradle test build
ls -lh build/libs/PiScaleMC-*.jar
```

Copy the built JAR into your server's `plugins/` folder and restart Paper/Folia.

---

## Option 2: WSL Ubuntu (Recommended on Windows 11)

```bash
sudo apt-get update
sudo apt-get install -y openjdk-21-jdk-headless unzip curl

# From inside WSL pointing at the workspace:
cd /mnt/c/Users/mc2co/.gemini/antigravity/scratch/piscalemc/plugin

curl -sL "https://services.gradle.org/distributions/gradle-8.10.2-bin.zip" -o /tmp/gradle.zip
sudo unzip -q -d /opt /tmp/gradle.zip
export PATH="/opt/gradle-8.10.2/bin:$PATH"

gradle test build
ls -lh build/libs/PiScaleMC-*.jar
```

> **Tip:** Building inside WSL avoids installing extra SDKs on the Windows host while compiling the exact same Java 21 bytecode used on the Pi 5.

---

## Option 3: Windows 11 (Native PowerShell)

```powershell
# 1. Install Eclipse Temurin JDK 21 (and optionally Gradle):
winget install EclipseAdoptium.Temurin.21.JDK
winget install Gradle.Gradle

# 2. Open a NEW PowerShell window so PATH refreshes, then verify:
java -version
javac -version
gradle --version

# 3. Build and run JUnit 5 tests:
cd C:\Users\mc2co\.gemini\antigravity\scratch\piscalemc\plugin
gradle test build
Get-ChildItem build\libs\PiScaleMC-*.jar
```

You can also use the helper script in `deploy/build-and-run-windows.ps1` to validate Java 21 and launch Paper/Folia locally.

---

## Common Issues

- **`error: invalid target release: 21`**: An older JDK (e.g. Java 8) is first on `PATH`. Set `JAVA_HOME` to your JDK 21 directory and prepend `%JAVA_HOME%\bin` (Windows) or `$JAVA_HOME/bin` (Linux/WSL).
- **Offline build / Maven resolution**: First build requires internet access to fetch `paper-api` from `https://repo.papermc.io/repository/maven-public/` and JUnit 5 from Maven Central. Subsequent builds work with `gradle test build --offline`.
- **Standalone core vs. Delta module**: `PiScalePlugin` loads `dev.piscalemc.delta.DeltaTrackerBootstrap` optionally via reflection. Both packages compile together in `plugin/` by default; removing `delta/` still compiles cleanly with `DeltaBridge.noop()`.
