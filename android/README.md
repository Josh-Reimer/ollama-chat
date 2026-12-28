# Ollama Chat for Android

A native Android version of Ollama Chat (Android 8 or later), written in Kotlin with Jetpack
Compose. Tools work through the same [plain text format](../docs/agent-line-format.md) as on
the desktop.

## Build

    ./gradlew assembleDebug

This needs the Android SDK and a JDK 17 or later with a compiler. The one in Android Studio
works: `export JAVA_HOME=/opt/android-studio/jbr`. The app is written to
`app/build/outputs/apk/debug/app-debug.apk`. Install it with `./gradlew installDebug`.

`./gradlew assembleRelease` makes a much smaller app, which has to be signed before it can
be installed.

## Connect

- **Ollama Cloud** needs an API key.
- **Ollama on a computer** only accepts other devices when it is started with
  `OLLAMA_HOST=0.0.0.0`. This lets everyone in the network use it, as Ollama has no
  password. Enter the computer's address, such as `192.168.1.20:11434`.
- **LM Studio** needs “Serve on Local Network” in its server settings.

API keys are encrypted with the Android Keystore. Connections to servers in the network are
usually plain HTTP, so only use them in a network you trust.

## Differences from the desktop app

- No tools for files and shell commands, no MCP servers and no Prompt Inspector.
- Web search uses Ollama or your own SearXNG server. The built-in one is not included.
- Replies may be cut off if the app is in the background for long. The text so far is kept.
- Chats are stored on the device only and are not shared with the desktop app.

## Development

    ./gradlew testDebugUnitTest lintDebug

| Folder | Purpose |
|---|---|
| `core/` | Text format, prompts, servers, tools and the conversation loop. Free of Android |
| `data/` | Database and settings |
| `ui/` | Screens |

`core/Alf.kt` is a port of `src/alf.py`. Change both together; `AlfTest.kt` mirrors
`tests/test_alf.py`.
