# Changes

## Unreleased

- New installs: Open WebUI no longer asks the model for a chat title, tags and follow-up questions after every reply. With small models that think first, this took minutes and held up the next reply. Chats are named after your first message instead. Existing installs keep their settings.

## 0.6.1

- llama.cpp: when replies become much slower than usual for a model, the Home page says so and what to do about it.
- The Models page now counts the memory of AMD and Intel graphics cards on Windows, and of AMD cards on Ubuntu, when it says which models fit your PC. Before, it only knew NVIDIA cards.
- The app shows that something started or stopped much sooner.
- Fixed a rare mix-up right after switching engines, where a timer of the old page could call something on the new one.
- New forms on GitHub to report a bug, or to say that your card works.

## 0.6.0

- Pictures: models that can see now take pictures in the chat, with llama.cpp.
- Settings page, with a switch to start the app with Windows. It is off unless you turn it on.
- Chat backup: save all your chats to one file and restore them later.
