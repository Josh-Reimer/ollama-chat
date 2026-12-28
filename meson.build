project('ollama-chat',
  version: '1.2.1',
  meson_version: '>= 1.0.0',
  license: 'GPL-3.0-or-later',
)

app_id = 'io.github.josh_reimer.OllamaChat'

i18n = import('i18n')
gnome = import('gnome')
python = import('python').find_installation('python3')

pkgdatadir = get_option('prefix') / get_option('datadir') / meson.project_name()
pkglibdir = get_option('prefix') / 'lib' / meson.project_name()
localedir = get_option('prefix') / get_option('localedir')

subdir('data')
subdir('src')
subdir('vendor')
subdir('po')
subdir('tests')

gnome.post_install(
  glib_compile_schemas: true,
  gtk_update_icon_cache: true,
  update_desktop_database: true,
)
