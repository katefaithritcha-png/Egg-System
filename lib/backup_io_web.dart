import 'dart:async';
// ignore: deprecated_member_use, avoid_web_libraries_in_flutter
import 'dart:html' as html;
import 'dart:typed_data';

Future<String> saveBackupBytesFile({
  required String fileName,
  required Uint8List bytes,
}) async {
  final String lower = fileName.toLowerCase();
  final String mime = lower.endsWith('.zip')
      ? 'application/zip'
      : 'application/json';
  final html.Blob blob = html.Blob(<Object>[bytes], mime);
  final String url = html.Url.createObjectUrlFromBlob(blob);
  html.AnchorElement(href: url)
    ..setAttribute('download', fileName)
    ..click();
  html.Url.revokeObjectUrl(url);
  return fileName;
}

Future<({String name, Uint8List bytes})?> pickBackupFile() async {
  final html.FileUploadInputElement input = html.FileUploadInputElement()
    ..accept = 'application/zip,.zip,application/json,.json'
    ..multiple = false;
  final Completer<({String name, Uint8List bytes})?> completer =
      Completer<({String name, Uint8List bytes})?>();
  input.onChange.listen((html.Event _) async {
    final List<html.File>? files = input.files;
    if (files == null || files.isEmpty) {
      if (!completer.isCompleted) {
        completer.complete(null);
      }
      return;
    }
    final html.File file = files.first;
    final html.FileReader reader = html.FileReader();
    reader.onLoad.listen((html.ProgressEvent _) {
      if (completer.isCompleted) {
        return;
      }
      final Object? result = reader.result;
      if (result is ByteBuffer) {
        completer.complete((
          name: file.name,
          bytes: result.asUint8List(),
        ));
      } else {
        completer.completeError(StateError('Could not read backup file.'));
      }
    });
    reader.onError.listen((html.ProgressEvent _) {
      if (!completer.isCompleted) {
        completer.completeError(StateError('Could not read backup file.'));
      }
    });
    reader.readAsArrayBuffer(file);
  });
  input.onAbort.listen((html.Event _) {
    if (!completer.isCompleted) {
      completer.complete(null);
    }
  });
  input.click();
  return completer.future.timeout(
    const Duration(minutes: 5),
    onTimeout: () => null,
  );
}
