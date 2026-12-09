import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';

import 'app_state.dart';
import 'app_theme.dart';
import 'auth_api.dart';
import 'backup_codec.dart';
import 'backup_io.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Admin Settings body — wrapped by EggScaffold in the router.
class SettingsBody extends StatefulWidget {
  const SettingsBody({super.key, required this.appState});

  final AppState appState;

  @override
  State<SettingsBody> createState() => _SettingsBodyState();
}

class _SettingsBodyState extends State<SettingsBody> {
  bool _busyBackup = false;
  bool _busyRestore = false;
  bool _busySms = false;
  String? _lastBackupAt;
  String? _status;
  Map<String, dynamic>? _otpStatus;

  AppState get appState => widget.appState;

  @override
  void initState() {
    super.initState();
    unawaited(_loadLastBackup());
    unawaited(_loadOtpStatus());
  }

  Future<void> _loadOtpStatus() async {
    final Map<String, dynamic> otp = await appState.fetchOtpSetupStatus();
    if (!mounted) {
      return;
    }
    setState(() => _otpStatus = otp);
  }

  Future<void> _sendTestSms() async {
    if (_busySms) {
      return;
    }
    setState(() {
      _busySms = true;
      _status = null;
    });
    try {
      final String message = await appState.sendPhilsmsTestSms(
        phone: appState.currentUser?.phone,
      );
      await _loadOtpStatus();
      if (!mounted) {
        return;
      }
      setState(() => _status = message);
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(message)));
    } on AuthException catch (error) {
      await _loadOtpStatus();
      if (!mounted) {
        return;
      }
      setState(() => _status = error.message);
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(error.message)));
    } catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _status = 'SMS test failed: $error');
    } finally {
      if (mounted) {
        setState(() => _busySms = false);
      }
    }
  }

  static const String _lastBackupAtKey = 'egg_system.last_backup_at';

  Future<void> _loadLastBackup() async {
    final SharedPreferences prefs = await SharedPreferences.getInstance();
    final String? iso = prefs.getString(_lastBackupAtKey);
    if (!mounted) {
      return;
    }
    setState(() => _lastBackupAt = iso);
  }

  Future<void> _downloadBackup() async {
    if (_busyBackup || _busyRestore) {
      return;
    }
    setState(() {
      _busyBackup = true;
      _status = null;
    });
    try {
      final ({List<int> bytes, String fileName}) zip = await appState
          .exportFarmBackupZip();
      final String saved = await saveBackupBytesFile(
        fileName: zip.fileName.isEmpty ? 'egg_system_backup.zip' : zip.fileName,
        bytes: zip.bytes,
      );
      final String now = DateTime.now().toUtc().toIso8601String();
      final SharedPreferences prefs = await SharedPreferences.getInstance();
      await prefs.setString(_lastBackupAtKey, now);
      if (!mounted) {
        return;
      }
      setState(() {
        _lastBackupAt = now;
        _status = 'ZIP backup saved: $saved';
      });
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(const SnackBar(content: Text('ZIP backup downloaded')));
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _status = error.message);
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(error.message)));
    } catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _status = 'Backup failed: $error');
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('Backup failed: $error')));
    } finally {
      if (mounted) {
        setState(() => _busyBackup = false);
      }
    }
  }

  Future<void> _restoreBackup() async {
    if (_busyBackup || _busyRestore) {
      return;
    }
    ({String name, Uint8List bytes})? picked;
    try {
      picked = await pickBackupFile();
    } catch (error) {
      if (!mounted) {
        return;
      }
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Could not open file picker: $error')),
      );
      return;
    }
    if (picked == null || picked.bytes.isEmpty) {
      return;
    }

    Map<String, dynamic> payload;
    try {
      payload = decodeFarmBackupBytes(name: picked.name, bytes: picked.bytes);
    } catch (error) {
      if (!mounted) {
        return;
      }
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('Invalid backup file: $error')));
      return;
    }

    if (payload['format'] != 'egg_system.farm_backup' ||
        payload['version'] != 1) {
      if (!mounted) {
        return;
      }
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Not a valid Egg System backup (expected format v1).'),
        ),
      );
      return;
    }

    if (!mounted) {
      return;
    }

    final TextEditingController confirmController = TextEditingController();
    final bool? confirmed = await showDialog<bool>(
      context: context,
      builder: (BuildContext context) {
        final EggColors colors = EggColors.of(context);
        return AlertDialog(
          backgroundColor: colors.cardFill,
          title: Text(
            'Restore backup?',
            style: TextStyle(color: colors.foreground),
          ),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              Text(
                'This replaces farm sales, inventory, production, grading, '
                'and staff accounts with the backup file.\n\n'
                'Type RESTORE to continue.',
                style: TextStyle(color: colors.mutedForeground, height: 1.35),
              ),
              const SizedBox(height: 14),
              TextField(
                controller: confirmController,
                autofocus: true,
                style: TextStyle(color: colors.foreground),
                decoration: InputDecoration(
                  hintText: 'RESTORE',
                  hintStyle: TextStyle(color: colors.mutedForeground),
                  enabledBorder: OutlineInputBorder(
                    borderSide: BorderSide(color: colors.border),
                  ),
                  focusedBorder: OutlineInputBorder(
                    borderSide: BorderSide(color: colors.primary),
                  ),
                ),
              ),
            ],
          ),
          actions: <Widget>[
            TextButton(
              onPressed: () => Navigator.of(context).pop(false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () {
                if (confirmController.text.trim().toUpperCase() == 'RESTORE') {
                  Navigator.of(context).pop(true);
                }
              },
              child: const Text('Restore'),
            ),
          ],
        );
      },
    );
    confirmController.dispose();
    if (confirmed != true) {
      return;
    }

    setState(() {
      _busyRestore = true;
      _status = null;
    });
    try {
      final Map<String, dynamic> result = await appState.restoreFarmBackup(
        payload,
      );
      if (!mounted) {
        return;
      }
      final int users = result['usersUpserted'] as int? ?? 0;
      setState(() {
        _status =
            'Restore complete. Farm ledger replaced · $users staff upserted.';
      });
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(_status!)));
    } on AuthException catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _status = error.message);
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(error.message)));
    } catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _status = 'Restore failed: $error');
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('Restore failed: $error')));
    } finally {
      if (mounted) {
        setState(() => _busyRestore = false);
      }
    }
  }

  String _formatBackupTime(String? iso) {
    if (iso == null || iso.isEmpty) {
      return 'Never';
    }
    final DateTime? parsed = DateTime.tryParse(iso)?.toLocal();
    if (parsed == null) {
      return iso;
    }
    String two(int n) => n.toString().padLeft(2, '0');
    return '${parsed.year}-${two(parsed.month)}-${two(parsed.day)} '
        '${two(parsed.hour)}:${two(parsed.minute)}';
  }

  Widget _buildSmsSetupCard(EggColors colors) {
    final Map<String, dynamic> otp = _otpStatus ?? <String, dynamic>{};
    final bool configured = otp['philsmsConfigured'] == true;
    final bool authenticated = otp['philsmsAuthenticated'] == true;
    final bool ready = otp['philsmsReady'] == true;
    final Object? authorizedRaw = otp['philsmsSenderAuthorized'];
    final String sender =
        '${otp['philsmsSenderId'] ?? 'SMARTSORT'}'.trim().isEmpty
        ? 'SMARTSORT'
        : '${otp['philsmsSenderId'] ?? 'SMARTSORT'}';
    final String balance = '${otp['philsmsBalance'] ?? '—'}';
    final String hint = '${otp['philsmsSetupHint'] ?? ''}'.trim();
    final List<String> steps = (otp['philsmsSetupSteps'] is List)
        ? (otp['philsmsSetupSteps'] as List)
              .map((Object? e) => '$e'.trim())
              .where((String s) => s.isNotEmpty)
              .toList()
        : <String>[
            'Open https://dashboard.philsms.com and sign in',
            'Go to Sender ID and register "$sender"',
            'Wait until status is Approved (often 2–3 days)',
            'Restart the farm, then tap Send test SMS',
          ];
    final String authLabel = !configured
        ? 'Token missing'
        : authenticated
        ? 'Connected'
        : 'Not connected';
    final String senderLabel = ready
        ? 'Approved & ready'
        : authorizedRaw == false
        ? 'Not approved yet'
        : 'Needs a test send';

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Text(
          ready
              ? 'SMS sign-in codes are ready for staff accounts that use the SMS channel.'
              : 'SMS OTP needs an approved PhilSMS Sender ID before codes can be delivered.',
          style: TextStyle(
            color: colors.mutedForeground,
            height: 1.4,
            fontSize: 13,
          ),
        ),
        const SizedBox(height: 12),
        _SmsStatusRow(label: 'API token', value: authLabel, colors: colors),
        _SmsStatusRow(label: 'Sender ID', value: sender, colors: colors),
        _SmsStatusRow(
          label: 'Sender status',
          value: senderLabel,
          colors: colors,
        ),
        _SmsStatusRow(label: 'Balance', value: balance, colors: colors),
        if (hint.isNotEmpty) ...<Widget>[
          const SizedBox(height: 10),
          Text(
            hint,
            style: TextStyle(
              color: ready ? colors.success : colors.warning,
              height: 1.4,
              fontSize: 12.5,
            ),
          ),
        ],
        if (!ready) ...<Widget>[
          const SizedBox(height: 12),
          Text(
            'Setup steps',
            style: TextStyle(
              color: colors.foreground,
              fontWeight: FontWeight.w700,
              fontSize: 13,
            ),
          ),
          const SizedBox(height: 6),
          ...steps.asMap().entries.map(
            (MapEntry<int, String> e) => Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Text(
                '${e.key + 1}. ${e.value}',
                style: TextStyle(
                  color: colors.mutedForeground,
                  height: 1.35,
                  fontSize: 12.5,
                ),
              ),
            ),
          ),
        ],
        const SizedBox(height: 14),
        Wrap(
          spacing: 10,
          runSpacing: 10,
          children: <Widget>[
            FilledButton.icon(
              onPressed: _busySms ? null : _sendTestSms,
              icon: _busySms
                  ? const SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.sms_outlined),
              label: Text(_busySms ? 'Sending…' : 'Send test SMS'),
            ),
            OutlinedButton.icon(
              onPressed: _busySms ? null : () => unawaited(_loadOtpStatus()),
              icon: const Icon(Icons.refresh_rounded),
              label: const Text('Refresh status'),
              style: OutlinedButton.styleFrom(
                foregroundColor: colors.primary,
                side: BorderSide(color: colors.glassBorder),
              ),
            ),
          ],
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final EggColors colors = EggColors.of(context);
    final bool online = appState.backendReachable && appState.isAuthenticated;

    return ListenableBuilder(
      listenable: appState.themeController,
      builder: (BuildContext context, Widget? _) {
        final bool dark = appState.themeController.isDark;
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            Row(
              children: <Widget>[
                Container(
                  width: 48,
                  height: 48,
                  decoration: BoxDecoration(
                    color: colors.primary.withValues(alpha: 0.12),
                    borderRadius: BorderRadius.circular(16),
                  ),
                  child: Icon(Icons.settings_outlined, color: colors.primary),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(
                        'Settings',
                        style: Theme.of(context).textTheme.headlineSmall
                            ?.copyWith(
                              color: colors.foreground,
                              fontWeight: FontWeight.w800,
                              letterSpacing: 0.2,
                            ),
                      ),
                      const SizedBox(height: 4),
                      Text(
                        appState.isAdmin
                            ? 'Choose how SmartSort looks, and back up farm data'
                            : 'Choose how SmartSort looks on this device',
                        style: TextStyle(
                          color: colors.mutedForeground,
                          height: 1.35,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
            const SizedBox(height: 18),
            if (appState.isAdmin) ...<Widget>[
              _SettingsCard(
                title: 'SMS OTP setup',
                icon: Icons.sms_outlined,
                child: _buildSmsSetupCard(colors),
              ),
              const SizedBox(height: 14),
            ],
            _SettingsCard(
              title: 'Appearance',
              icon: Icons.dark_mode_outlined,
              child: SwitchListTile.adaptive(
                contentPadding: EdgeInsets.zero,
                title: Text(
                  'Dark mode',
                  style: TextStyle(
                    color: colors.foreground,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                subtitle: Text(
                  dark
                      ? 'Dark theme — easy on the eyes in the packing area'
                      : 'Light theme — bright and clear for daytime use',
                  style: TextStyle(color: colors.mutedForeground),
                ),
                value: dark,
                activeThumbColor: colors.primary,
                onChanged: (bool value) {
                  unawaited(appState.themeController.setDarkMode(value));
                },
              ),
            ),
            if (appState.isAdmin) ...<Widget>[
              const SizedBox(height: 14),
              _SettingsCard(
                title: 'Backup & Restore',
                icon: Icons.backup_outlined,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: <Widget>[
                    Text(
                      'Download a backup of your farm records and staff accounts. '
                      'Restore puts that backup back in place if you ever need a reset.',
                      style: TextStyle(
                        color: colors.mutedForeground,
                        height: 1.4,
                        fontSize: 13,
                      ),
                    ),
                    const SizedBox(height: 12),
                    Text(
                      'Last backup: ${_formatBackupTime(_lastBackupAt)}',
                      style: TextStyle(
                        color: colors.foreground,
                        fontWeight: FontWeight.w600,
                        fontSize: 13,
                      ),
                    ),
                    if (_status != null) ...<Widget>[
                      const SizedBox(height: 8),
                      Text(
                        _status!,
                        style: TextStyle(
                          color: colors.mutedForeground,
                          fontSize: 12.5,
                          height: 1.35,
                        ),
                      ),
                    ],
                    const SizedBox(height: 16),
                    Wrap(
                      spacing: 10,
                      runSpacing: 10,
                      children: <Widget>[
                        FilledButton.icon(
                          onPressed: (!online || _busyBackup || _busyRestore)
                              ? null
                              : _downloadBackup,
                          icon: _busyBackup
                              ? const SizedBox(
                                  width: 16,
                                  height: 16,
                                  child: CircularProgressIndicator(
                                    strokeWidth: 2,
                                  ),
                                )
                              : const Icon(Icons.download_outlined),
                          label: Text(
                            _busyBackup ? 'Preparing…' : 'Download backup',
                          ),
                        ),
                        OutlinedButton.icon(
                          onPressed: (!online || _busyBackup || _busyRestore)
                              ? null
                              : _restoreBackup,
                          icon: _busyRestore
                              ? const SizedBox(
                                  width: 16,
                                  height: 16,
                                  child: CircularProgressIndicator(
                                    strokeWidth: 2,
                                  ),
                                )
                              : const Icon(Icons.upload_file_outlined),
                          label: Text(
                            _busyRestore ? 'Restoring…' : 'Restore from file',
                          ),
                          style: OutlinedButton.styleFrom(
                            foregroundColor: colors.primary,
                            side: BorderSide(color: colors.glassBorder),
                          ),
                        ),
                      ],
                    ),
                    if (!online) ...<Widget>[
                      const SizedBox(height: 10),
                      Text(
                        'Connect to SmartSort online to back up or restore.',
                        style: TextStyle(color: colors.warning, fontSize: 12.5),
                      ),
                    ],
                  ],
                ),
              ),
            ],
          ],
        );
      },
    );
  }
}

class _SettingsCard extends StatelessWidget {
  const _SettingsCard({
    required this.title,
    required this.icon,
    required this.child,
  });

  final String title;
  final IconData icon;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final EggColors colors = EggColors.of(context);
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: colors.glassBackground,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: colors.glassBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Row(
            children: <Widget>[
              Icon(icon, color: colors.primary, size: 18),
              const SizedBox(width: 8),
              Text(
                title,
                style: TextStyle(
                  color: colors.primary,
                  fontWeight: FontWeight.w800,
                  letterSpacing: 0.4,
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          child,
        ],
      ),
    );
  }
}

class _SmsStatusRow extends StatelessWidget {
  const _SmsStatusRow({
    required this.label,
    required this.value,
    required this.colors,
  });

  final String label;
  final String value;
  final EggColors colors;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Row(
        children: <Widget>[
          SizedBox(
            width: 110,
            child: Text(
              label,
              style: TextStyle(color: colors.mutedForeground, fontSize: 12.5),
            ),
          ),
          Expanded(
            child: Text(
              value,
              style: TextStyle(
                color: colors.foreground,
                fontWeight: FontWeight.w600,
                fontSize: 13,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
