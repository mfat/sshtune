po_dir = meson.project_source_root() / 'po'

desktop_file = i18n.merge_file(
  input: 'io.github.mfat.sshtune.desktop.in',
  output: 'io.github.mfat.sshtune.desktop',
  type: 'desktop',
  po_dir: po_dir,
  install: true,
  install_dir: datadir / 'applications',
)
desktop_file_validate = find_program('desktop-file-validate', required: false)
if desktop_file_validate.found()
  test('validate-desktop', desktop_file_validate, args: [desktop_file])
endif

metainfo_file = i18n.merge_file(
  input: 'io.github.mfat.sshtune.metainfo.xml.in',
  output: 'io.github.mfat.sshtune.metainfo.xml',
  type: 'xml',
  po_dir: po_dir,
  install: true,
  install_dir: datadir / 'metainfo',
)
appstreamcli = find_program('appstreamcli', required: false)
if appstreamcli.found()
  test('validate-metainfo', appstreamcli,
    args: ['validate', '--no-net', '--explain', metainfo_file])
endif

install_data('icons/hicolor/scalable/apps/io.github.mfat.sshtune.svg',
  install_dir: datadir / 'icons' / 'hicolor' / 'scalable' / 'apps')
install_data('icons/hicolor/symbolic/apps/io.github.mfat.sshtune-symbolic.svg',
  install_dir: datadir / 'icons' / 'hicolor' / 'symbolic' / 'apps')

install_man('sshtune.1')
