# Build-time configuration the app reads to find its translations and the
# bundled gtkghostty (a source checkout or pip install has no such module).
conf = configuration_data()
conf.set('LOCALEDIR', localedir)
conf.set('MODULEDIR', moduledir)
conf.set('GTKGHOSTTY_LIBDIR', gtkghostty_libdir)

configure_file(
  input: 'build_config.py.in',
  output: 'build_config.py',
  configuration: conf,
  install: true,
  install_dir: moduledir / 'sshtune',
)

install_subdir('sshtune',
  install_dir: moduledir,
  exclude_directories: ['__pycache__', 'core/__pycache__', 'gtk/__pycache__',
                        'platform/__pycache__', 'platform/windows/__pycache__'],
)

configure_file(
  input: 'sshtune.in',
  output: 'sshtune',
  configuration: conf,
  install: true,
  install_dir: bindir,
  install_mode: 'rwxr-xr-x',
)
