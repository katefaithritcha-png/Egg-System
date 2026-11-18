import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:open_filex/open_filex.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:path_provider/path_provider.dart';
import 'package:url_launcher/url_launcher.dart';

import 'api_config.dart';

class AppReleaseInfo {
  const AppReleaseInfo({
    required this.versionName,
    required this.versionCode,
    required this.apkUrl,
    this.changelog = '',
  });

  factory AppReleaseInfo.fromJson(Map<String, dynamic> json) {
    final String apkUrl = (json['apkUrl'] as String?)?.trim().isNotEmpty == true
        ? (json['apkUrl'] as String).trim()
        : (json['apkUrlWorker'] as String?)?.trim().isNotEmpty == true
            ? (json['apkUrlWorker'] as String).trim()
            : '${ApiConfig.farmTunnelUrl}/downloads/smartsort.apk';
    return AppReleaseInfo(
      versionName: json['versionName'] as String? ?? '',
      versionCode: (json['versionCode'] as num?)?.toInt() ?? 0,
      apkUrl: apkUrl,
      changelog: json['changelog'] as String? ?? '',
    );
  }

  final String versionName;
  final int versionCode;
  final String apkUrl;
  final String changelog;
}

class AppUpdateService {
  static const String publicDownloadPage =
      '${ApiConfig.workersFarmUrl}/downloads';
  static const String publicApkUrl =
      '${ApiConfig.farmTunnelUrl}/downloads/smartsort.apk';

  static Future<AppReleaseInfo?> fetchLatest() async {
    final List<String> bases = <String>[
      ApiConfig.workersFarmUrl,
      ApiConfig.farmTunnelUrl,
    ];
    for (final String base in bases) {
      try {
        final http.Response response = await http
            .get(Uri.parse('$base/downloads/version.json'))
            .timeout(const Duration(seconds: 12));
        if (response.statusCode < 200 || response.statusCode >= 300) {
          continue;
        }
        final Object? parsed = jsonDecode(response.body);
        if (parsed is Map<String, dynamic>) {
          return AppReleaseInfo.fromJson(parsed);
        }
        if (parsed is Map) {
          return AppReleaseInfo.fromJson(Map<String, dynamic>.from(parsed));
        }
      } catch (_) {
        continue;
      }
    }
    return null;
  }

  static Future<bool> isUpdateAvailable() async {
    if (kIsWeb || !Platform.isAndroid) {
      return false;
    }
    final AppReleaseInfo? latest = await fetchLatest();
    if (latest == null || latest.versionCode <= 0) {
      return false;
    }
    final PackageInfo info = await PackageInfo.fromPlatform();
    final int current = int.tryParse(info.buildNumber) ?? 0;
    return latest.versionCode > current;
  }

  static Future<void> openDownloadPage() async {
    final Uri uri = Uri.parse(publicDownloadPage);
    await launchUrl(uri, mode: LaunchMode.externalApplication);
  }

  static Future<void> openApkInBrowser() async {
    final Uri uri = Uri.parse(publicApkUrl);
    await launchUrl(uri, mode: LaunchMode.externalApplication);
  }

  /// Download APK to cache and hand off to the Android package installer.
  static Future<String> downloadAndInstall(AppReleaseInfo release) async {
    if (kIsWeb || !Platform.isAndroid) {
      await openApkInBrowser();
      return 'Opened download page.';
    }
    final Directory dir = await getTemporaryDirectory();
    final File out = File('${dir.path}/smartsort-${release.versionCode}.apk');
    final http.Response response = await http
        .get(Uri.parse(release.apkUrl))
        .timeout(const Duration(minutes: 5));
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw Exception('Download failed (${response.statusCode})');
    }
    await out.writeAsBytes(response.bodyBytes, flush: true);
    final OpenResult result = await OpenFilex.open(
      out.path,
      type: 'application/vnd.android.package-archive',
    );
    if (result.type != ResultType.done) {
      // Fallback: open browser download.
      await openApkInBrowser();
      return result.message;
    }
    return 'Installer opened for ${release.versionName}.';
  }
}
