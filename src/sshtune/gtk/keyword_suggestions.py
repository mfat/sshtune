"""OpenSSH keywords offered as suggestions, and how the suggestion list
is styled.

Copied from SSH Pilot (ssh_option_list.py, keyword list and suggestion
styling only); see NOTICE.
"""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gtk  # noqa: E402

#: OpenSSH client keywords offered in the keyword menu. A convenience, not a
#: gate: anything else can still be typed, so a keyword missing here is never
#: unusable. Config-file structure (``Host``, ``Match``, ``Include``) is left
#: out because it is not an option.
OPENSSH_KEYWORDS = (
    'AddKeysToAgent', 'AddressFamily', 'BatchMode', 'BindAddress', 'BindInterface',
    'CanonicalDomains', 'CanonicalizeFallbackLocal', 'CanonicalizeHostname',
    'CanonicalizeMaxDots', 'CanonicalizePermittedCNAMEs', 'CASignatureAlgorithms',
    'CertificateFile', 'ChannelTimeout', 'CheckHostIP', 'Ciphers',
    'ClearAllForwardings', 'Compression', 'ConnectionAttempts', 'ConnectTimeout',
    'ControlMaster', 'ControlPath', 'ControlPersist', 'DynamicForward',
    'EnableEscapeCommandline', 'EnableSSHKeysign', 'EscapeChar',
    'ExitOnForwardFailure', 'FingerprintHash', 'ForkAfterAuthentication',
    'ForwardAgent', 'ForwardX11', 'ForwardX11Timeout', 'ForwardX11Trusted',
    'GatewayPorts', 'GlobalKnownHostsFile', 'GSSAPIAuthentication',
    'GSSAPIClientIdentity', 'GSSAPIDelegateCredentials', 'GSSAPIKeyExchange',
    'GSSAPIRenewalForcesRekey', 'GSSAPIServerIdentity', 'GSSAPITrustDns',
    'HashKnownHosts', 'HostbasedAcceptedAlgorithms', 'HostbasedAuthentication',
    'HostKeyAlgorithms', 'HostKeyAlias', 'HostName', 'IdentitiesOnly',
    'IdentityAgent', 'IdentityFile', 'IgnoreUnknown', 'IPQoS',
    'KbdInteractiveAuthentication', 'KbdInteractiveDevices', 'KexAlgorithms',
    'KnownHostsCommand', 'LocalCommand', 'LocalForward', 'LogLevel', 'MACs',
    'NoHostAuthenticationForLocalhost', 'NumberOfPasswordPrompts',
    'ObscureKeystrokeTiming', 'PasswordAuthentication', 'PermitLocalCommand',
    'PermitRemoteOpen', 'PKCS11Provider', 'Port', 'PreferredAuthentications',
    'ProxyCommand', 'ProxyJump', 'ProxyUseFdpass', 'PubkeyAcceptedAlgorithms',
    'PubkeyAuthentication', 'RekeyLimit', 'RemoteCommand', 'RemoteForward',
    'RequestTTY', 'RequiredRSASize', 'RevokedHostKeys', 'SecurityKeyProvider',
    'SendEnv', 'ServerAliveCountMax', 'ServerAliveInterval', 'SessionType',
    'SetEnv', 'StdinNull', 'StreamLocalBindMask', 'StreamLocalBindUnlink',
    'StrictHostKeyChecking', 'SyslogFacility', 'Tag', 'TCPKeepAlive', 'Tunnel',
    'TunnelDevice', 'UpdateHostKeys', 'User', 'UserKnownHostsFile',
    'VerifyHostKeyDNS', 'VisualHostKey', 'XAuthLocation',
)


#: The suggestion lists are menus ("menu" popovers), which mark only the row
#: under the pointer: a row picked with Up/Down was selected unseen, so the
#: keys looked dead. The selected row is marked as a menu marks its item.
_SUGGESTION_CSS = """
popover.keyword-suggestions list > row { border-radius: 6px; }
popover.keyword-suggestions list > row:selected {
  background-color: alpha(currentColor, 0.1);
  color: inherit;
}
"""
_suggestion_css_installed = False


def style_keyword_suggestions(popover: Gtk.Popover) -> None:
    """Style a keyword suggestion list (here and in Advanced
    Configuration): the row Up/Down select is marked."""
    global _suggestion_css_installed
    display = Gdk.Display.get_default()
    if not _suggestion_css_installed and display is not None:
        provider = Gtk.CssProvider()
        provider.load_from_data(_SUGGESTION_CSS.encode("utf-8"))
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        _suggestion_css_installed = True
    popover.add_css_class("keyword-suggestions")
