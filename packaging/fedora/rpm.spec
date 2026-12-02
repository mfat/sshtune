Name:           sshtune
Version:        %{?version}%{!?version:0.2.1}
Release:        1%{?dist}
Summary:        Edit, inspect and test SSH client configuration

License:        GPL-3.0-or-later
URL:            https://github.com/mfat/sshtune
Source0:        %{url}/archive/refs/tags/v%{version}.tar.gz#/%{name}-%{version}.tar.gz

# Not noarch: the Test Terminal's gtkghostty library (subprojects/gtkghostty)
# is compiled into the package, privately under %%{_libdir}/sshtune, where
# libghostty-vt is available at build time.
# 0.60 for the built-in python.purelibdir option used in %%build.
BuildRequires:  meson >= 0.60
BuildRequires:  ninja-build
BuildRequires:  python3-devel
BuildRequires:  gettext
# Both validators are run by `meson test` during %%check.
BuildRequires:  desktop-file-utils
BuildRequires:  appstream
# gnome.post_install() resolves these at configure time.
BuildRequires:  gtk-update-icon-cache
BuildRequires:  gcc
BuildRequires:  gtk4-devel
BuildRequires:  pkgconfig(gobject-introspection-1.0)

# The bundled gtkghostty is private to the app: it provides nothing to other
# packages, and what it links against comes with GTK, required below anyway.
%global __provides_exclude_from ^%{_libdir}/%{name}/.*$
%global __requires_exclude_from ^%{_libdir}/%{name}/.*$
# Its copy of libghostty-vt is linked by Zig, which writes no GNU build-id
# note; rpmbuild would otherwise refuse the package over it.
%global _missing_build_ids_terminate_build 0
# po/LINGUAS may be empty: an empty %%files manifest must not fail the build.
%global _empty_manifest_terminate_build 0

%{!?_metainfodir:%global _metainfodir %{_datadir}/metainfo}

Requires:       python3-gobject >= 3.48
Requires:       gtk4 >= 4.14
# 1.5 for Adw.Dialog / Adw.AlertDialog.
Requires:       libadwaita >= 1.5
Requires:       openssh-clients
# Highlighting in the Raw view; the editor works without it.
Recommends:     gtksourceview5

%description
sshtune edits OpenSSH client configuration files as they are and shows what
ssh makes of them: for any host, the values ssh uses and the line each comes
from, asked of the system's own OpenSSH. It finds problems ssh would complain
about and tests connections, with a trace of each step.

%prep
%autosetup -n %{name}-%{version}

%build
# The payload goes to %%{_datadir}/sshtune, not %%{python3_sitelib}: that
# path carries the Python minor version, and an RPM installed on a distro
# with another Python would put its files where no interpreter looks. The
# launcher and build_config.py read the path from Meson either way.
#
# gtkghostty explicitly: %%meson passes --auto-features=enabled, which would
# make it required where no libghostty-vt exists (COPR). Enabled when
# pkg-config finds the library (the GitHub build puts it on PKG_CONFIG_PATH).
%meson -Dpython.purelibdir=%{_datadir}/%{name} \
  -Dgtkghostty=%(pkg-config --exists 'libghostty-vt >= 1.0.0' && echo enabled || echo disabled)
%meson_build

%install
%meson_install
# Byte-compile explicitly: the automatic pass only walks %%{python3_sitelib}.
%{?py_byte_compile:%py_byte_compile %{python3} %{buildroot}%{_datadir}/%{name}}
# The bundled gtkghostty's unversioned .so link is a development file.
rm -f %{buildroot}%{_libdir}/%{name}/libgtkghostty-1.so
%find_lang %{name} || touch %{name}.lang

%check
%meson_test

%files -f %{name}.lang
%license LICENSE
%license NOTICE
%license subprojects/gtkghostty/COPYING
%license subprojects/gtkghostty/NOTICE
%doc README.md
%{_bindir}/sshtune
%{_datadir}/%{name}/
%if "%(pkg-config --exists 'libghostty-vt >= 1.0.0' && echo yes)" == "yes"
%{_libdir}/%{name}/
%endif
%{_datadir}/applications/io.github.mfat.sshtune.desktop
%{_metainfodir}/io.github.mfat.sshtune.metainfo.xml
%{_datadir}/icons/hicolor/scalable/apps/io.github.mfat.sshtune.svg
%{_datadir}/icons/hicolor/symbolic/apps/io.github.mfat.sshtune-symbolic.svg
%{_mandir}/man1/sshtune.1*

%changelog
* Wed Dec 02 2026 mFat <mah.fat@gmail.com> - 0.2.1-1
- First stable release

* Wed Dec 02 2026 mFat <mah.fat@gmail.com> - 0.2.0-1
- Second development release: the line behind each value is OpenSSH's own answer

* Tue Dec 01 2026 mFat <mah.fat@gmail.com> - 0.1.0-1
- First development release
