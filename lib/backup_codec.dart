import 'dart:convert';
import 'dart:typed_data';

import 'package:archive/archive.dart';

/// Decode a picked backup file (`.zip` with `farm_backup.json`, or raw `.json`).
Map<String, dynamic> decodeFarmBackupBytes({
  required String name,
  required Uint8List bytes,
}) {
  final String lower = name.toLowerCase();
  if (lower.endsWith('.zip')) {
    final Archive archive = ZipDecoder().decodeBytes(bytes);
    ArchiveFile? jsonFile;
    for (final ArchiveFile file in archive.files) {
      if (!file.isFile) {
        continue;
      }
      final String fileName = file.name.replaceAll('\\', '/').split('/').last;
      if (fileName.toLowerCase() == 'farm_backup.json') {
        jsonFile = file;
        break;
      }
      if (fileName.toLowerCase().endsWith('.json') && jsonFile == null) {
        jsonFile = file;
      }
    }
    if (jsonFile == null) {
      throw const FormatException(
        'ZIP has no farm_backup.json inside.',
      );
    }
    final List<int> content = jsonFile.content as List<int>;
    final Object? parsed = jsonDecode(utf8.decode(content));
    if (parsed is! Map) {
      throw const FormatException('farm_backup.json must be a JSON object.');
    }
    return Map<String, dynamic>.from(parsed);
  }

  final Object? parsed = jsonDecode(utf8.decode(bytes));
  if (parsed is! Map) {
    throw const FormatException('Backup root must be a JSON object.');
  }
  return Map<String, dynamic>.from(parsed);
}
