project('sshtune',
  version: '0.1.0',  # keep in sync with src/sshtune/__init__.py and pyproject.toml
  license: 'GPL-3.0-or-later',
  meson_version: '>= 0.59.0',
)

gnome = import('gnome')
fs = import('fs')
python = import('python')
i18n = import('i18n')

py = python.find_installation('python3')

app_id = 'io.github.mfat.sshtune'

prefix = get_option('prefix')
datadir = prefix / get_option('datadir')
bindir = prefix / get_option('bindir')
localedir = prefix / get_option('localedir')
moduledir = py.get_install_dir()

# The gtkghostty terminal widget (Test Terminal), built from the copy in
# subprojects/gtkghostty (scripts/update-gtkghostty.sh) and installed
# privately into <libdir>/sshtune, as SSH Pilot does. It needs libghostty-vt,
# which distributions do not package yet: builds that have it build the
# widget, the others leave it out and Test Terminal is not offered.
gtkghostty_libdir = ''
gtkghostty_deps_found = true
foreach dep : [['libghostty-vt', '>= 1.0.0'], ['gtk4', '>= 4.14'],
               ['gobject-introspection-1.0', '>= 1.66']]
  if gtkghostty_deps_found
    gtkghostty_deps_found = dependency(dep[0], version: dep[1],
      required: get_option('gtkghostty')).found()
  endif
endforeach
if gtkghostty_deps_found and not get_option('gtkghostty').disabled()
  subproject('gtkghostty', default_options: [
    'private_libdir=sshtune',
    'introspection=true',
  ])
  gtkghostty_libdir = prefix / get_option('libdir') / 'sshtune'
  if get_option('bundle_libghostty_vt') and host_machine.system() == 'linux'
    # Under its soname, so the widget's DT_NEEDED resolves to this copy once
    # terminal_support.py has loaded it from here.
    ghostty_vt = dependency('libghostty-vt')
    install_data(ghostty_vt.get_variable(pkgconfig: 'libdir') / 'libghostty-vt.so.' + ghostty_vt.version(),
      rename: 'libghostty-vt.so.1',
      install_dir: get_option('libdir') / 'sshtune',
    )
    ghostty_vt_licences = ghostty_vt.get_variable(pkgconfig: 'prefix') / 'share' / 'licenses' / 'libghostty-vt'
    foreach licence : ['LICENSE', 'third-party.json']
      if fs.is_file(ghostty_vt_licences / licence)
        install_data(ghostty_vt_licences / licence,
          install_dir: get_option('libdir') / 'sshtune' / 'licenses' / 'libghostty-vt')
      endif
    endforeach
  endif
endif

subdir('data')
subdir('src')
subdir('po')

summary({'Test Terminal (bundled gtkghostty)': gtkghostty_libdir != '' ? gtkghostty_libdir : 'no'},
  section: 'Features')

gnome.post_install(
  gtk_update_icon_cache: true,
  update_desktop_database: true,
)
