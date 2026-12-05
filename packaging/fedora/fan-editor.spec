# Fedora package for Fan Editor. Built on COPR from the GitHub release archive:
#   copr-cli build <user>/fan-editor packaging/fedora/fan-editor.spec   (see packaging/README.md)
%global srcversion 0.1.0.dev0

Name:           fan-editor
Version:        0.1.0~dev0
Release:        1%{?dist}
Summary:        Fan curves, power limits, battery limit and keyboard lighting for ASUS TUF laptops

# Code is GPL-3.0-or-later; the bundled IBM Plex fonts are OFL-1.1.
License:        GPL-3.0-or-later AND OFL-1.1
URL:            https://github.com/Zorks00/fan-editor
Source0:        %{url}/releases/download/v%{srcversion}/fan-editor-%{srcversion}.tar.gz

BuildArch:      noarch
BuildRequires:  python3-devel
BuildRequires:  python3-dbus-fast
BuildRequires:  systemd-rpm-macros
BuildRequires:  desktop-file-utils

Requires:       python3-dbus-fast
Requires:       python3-pyside6
Requires:       polkit
Requires:       hicolor-icon-theme

%description
Fan Editor controls ASUS TUF (and similar ROG) laptops on Linux: custom fan curves, CPU and
GPU power limits, the battery charge limit, keyboard lighting, graphics mode and the screen
refresh rate. Profiles switch on Fn+F5 or when the charger is plugged in. It has a compact
desktop app, a terminal command (fanedit) and a small root service (faneditord) that checks
every change against the laptop's limits before writing it.

%prep
%autosetup -n fan-editor-%{srcversion}

%generate_buildrequires
%pyproject_buildrequires

%build
%pyproject_wheel

%install
%pyproject_install
%pyproject_save_files faneditor

install -Dpm0644 data/faneditord.service %{buildroot}%{_unitdir}/faneditord.service
# Enabled on install by %%systemd_post, so users only run dnf install.
install -Dpm0644 data/80-fan-editor.preset %{buildroot}%{_presetdir}/80-fan-editor.preset
install -Dpm0644 data/io.github.zorks00.FanEditor.conf \
    %{buildroot}%{_datadir}/dbus-1/system.d/io.github.zorks00.FanEditor.conf
install -Dpm0644 data/io.github.zorks00.FanEditor.service \
    %{buildroot}%{_datadir}/dbus-1/system-services/io.github.zorks00.FanEditor.service
install -Dpm0644 data/io.github.zorks00.FanEditor.policy \
    %{buildroot}%{_datadir}/polkit-1/actions/io.github.zorks00.FanEditor.policy
install -Dpm0644 data/io.github.zorks00.FanEditor.desktop \
    %{buildroot}%{_datadir}/applications/io.github.zorks00.FanEditor.desktop
install -Dpm0644 src/faneditor/gui/icons/fan-editor.svg \
    %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/io.github.zorks00.FanEditor.svg
install -Dpm0644 data/fanedit.1 %{buildroot}%{_mandir}/man1/fanedit.1

export PYTHONPATH=%{buildroot}%{python3_sitelib}
install -d %{buildroot}%{bash_completions_dir} %{buildroot}%{zsh_completions_dir} \
    %{buildroot}%{fish_completions_dir}
%{python3} -m faneditor.cli.main completion bash > %{buildroot}%{bash_completions_dir}/fanedit
%{python3} -m faneditor.cli.main completion zsh > %{buildroot}%{zsh_completions_dir}/_fanedit
%{python3} -m faneditor.cli.main completion fish > %{buildroot}%{fish_completions_dir}/fanedit.fish

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/io.github.zorks00.FanEditor.desktop
# The GUI modules need a display and PySide6, so only the service and CLI are imported here.
%pyproject_check_import -e 'faneditor.gui*'

%post
%systemd_post faneditord.service
# A fresh install starts the service at once (the preset enables it for later boots).
if [ $1 -eq 1 ]; then systemctl start faneditord.service >/dev/null 2>&1 || :; fi

%preun
%systemd_preun faneditord.service

%postun
%systemd_postun_with_restart faneditord.service

%files -f %{pyproject_files}
%license LICENSE src/faneditor/gui/fonts/OFL-IBM-Plex.txt
%doc README.md CHANGELOG.md
%{_bindir}/fanedit
%{_bindir}/faneditord
%{_bindir}/fan-editor
%{_unitdir}/faneditord.service
%{_presetdir}/80-fan-editor.preset
%{_datadir}/dbus-1/system.d/io.github.zorks00.FanEditor.conf
%{_datadir}/dbus-1/system-services/io.github.zorks00.FanEditor.service
%{_datadir}/polkit-1/actions/io.github.zorks00.FanEditor.policy
%{_datadir}/applications/io.github.zorks00.FanEditor.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.zorks00.FanEditor.svg
%{_mandir}/man1/fanedit.1*
%{bash_completions_dir}/fanedit
%{zsh_completions_dir}/_fanedit
%{fish_completions_dir}/fanedit.fish

%changelog
* Thu Dec 03 2026 Zorks00 - 0.1.0~dev0-1
- First package
