gnome.compile_resources('ollama-chat',
  'ollama-chat.gresource.xml',
  gresource_bundle: true,
  install: true,
  install_dir: pkgdatadir,
)

conf = configuration_data({
  'PYTHON': python.full_path(),
  'APP_ID': app_id,
  'VERSION': meson.project_version(),
  'PKGDATADIR': pkgdatadir,
  'LOCALEDIR': localedir,
  'SEARXNG_DIR': pkglibdir,
})

configure_file(
  input: 'ollama-chat.in',
  output: 'ollama-chat',
  configuration: conf,
  install: true,
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x',
)

config_py = configure_file(
  input: 'config.py.in',
  output: 'config.py',
  configuration: conf,
)

install_data(
  config_py,
  '__init__.py',
  'alf.py',
  'application.py',
  'chat_view.py',
  'dev_panel.py',
  'devlog.py',
  'dialogs.py',
  'engine.py',
  'markdown.py',
  'mcp.py',
  'message_widgets.py',
  'model_picker.py',
  'net.py',
  'preferences.py',
  'prompt.py',
  'providers.py',
  'searxng.py',
  'secrets.py',
  'store.py',
  'tools.py',
  'tools_popover.py',
  'window.py',
  install_dir: pkgdatadir / 'ollama_chat',
)
