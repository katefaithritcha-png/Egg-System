import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart' as firebase_auth;
import 'package:firebase_core/firebase_core.dart';

import 'auth_api.dart';
import 'api_config.dart';
import 'egg_record.dart';
import 'egg_record_store.dart';
import 'egg_sync_engine.dart';
import 'app_theme.dart';
import 'flutter_conversion.dart';
import 'iot_egg_reading.dart';
import 'offline_store.dart';
import 'secure_session_store.dart';

class ProductionRecord {
  const ProductionRecord({
    required this.id,
    required this.date,
    required this.timeSlot,
    required this.source,
    required this.count,
    required this.method,
  });

  factory ProductionRecord.fromJson(Map<String, dynamic> json) {
    return ProductionRecord(
      id: json['id'] as String? ?? '',
      date: json['date'] as String? ?? '',
      timeSlot: json['timeSlot'] as String? ?? '',
      source: json['source'] as String? ?? '',
      count: json['count'] as int? ?? 0,
      method: json['method'] as String? ?? 'Manual',
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'id': id,
        'date': date,
        'timeSlot': timeSlot,
        'source': source,
        'count': count,
        'method': method,
      };

  final String id;
  final String date;
  final String timeSlot;
  final String source;
  final int count;
  final String method;
}

class GradingRecord {
  const GradingRecord({
    required this.id,
    required this.date,
    required this.time,
    required this.batchId,
    required this.size,
    required this.quality,
    required this.quantity,
    required this.gradedBy,
  });

  factory GradingRecord.fromJson(Map<String, dynamic> json) {
    return GradingRecord(
      id: json['id'] as String? ?? '',
      date: json['date'] as String? ?? '',
      time: json['time'] as String? ?? '',
      batchId: json['batchId'] as String? ?? '',
      size: json['size'] as String? ?? '',
      quality: json['quality'] as String? ?? '',
      quantity: json['quantity'] as int? ?? 0,
      gradedBy: json['gradedBy'] as String? ?? '',
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'id': id,
        'date': date,
        'time': time,
        'batchId': batchId,
        'size': size,
        'quality': quality,
        'quantity': quantity,
        'gradedBy': gradedBy,
      };

  final String id;
  final String date;
  final String time;
  final String batchId;
  final String size;
  final String quality;
  final int quantity;
  final String gradedBy;
}

class EggSale {
  const EggSale({
    required this.id,
    required this.createdAt,
    required this.soldBy,
    required this.size,
    required this.quantity,
    required this.unitPrice,
    required this.buyer,
    required this.payment,
    required this.sellerName,
    required this.sellerEmail,
  });

  factory EggSale.fromJson(Map<String, dynamic> json) {
    return EggSale(
      id: json['id'] as String? ?? '',
      createdAt: json['createdAt'] as String? ?? '',
      soldBy: json['soldBy'] as String? ?? 'tray',
      size: json['size'] as String? ?? 'Large',
      quantity: json['quantity'] as int? ?? 0,
      unitPrice: (json['unitPrice'] as num?)?.toDouble() ?? 0,
      buyer: json['buyer'] as String? ?? '',
      payment: json['payment'] as String? ?? 'Cash',
      sellerName: json['sellerName'] as String? ?? '',
      sellerEmail: json['sellerEmail'] as String? ?? '',
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'id': id,
        'createdAt': createdAt,
        'soldBy': soldBy,
        'size': size,
        'quantity': quantity,
        'unitPrice': unitPrice,
        'buyer': buyer,
        'payment': payment,
        'sellerName': sellerName,
        'sellerEmail': sellerEmail,
      };

  final String id;
  final String createdAt;
  final String soldBy;
  final String size;
  final int quantity;
  final double unitPrice;
  final String buyer;
  final String payment;
  final String sellerName;
  final String sellerEmail;

  bool get perTray => soldBy == 'tray';

  int get eggCount => perTray ? quantity * 30 : quantity;

  double get total => quantity * unitPrice;
}

class GradingSummary {
  const GradingSummary({
    required this.label,
    required this.quantity,
    required this.color,
  });

  final String label;
  final int quantity;
  final Color color;
}

class InventoryItem {
  const InventoryItem({
    required this.id,
    required this.name,
    required this.sku,
    required this.category,
    required this.zoneId,
    required this.quantity,
    required this.minThreshold,
    required this.maxCapacity,
    required this.unit,
  });

  final String id;
  final String name;
  final String sku;
  final String category;
  final String? zoneId;
  final int quantity;
  final int minThreshold;
  final int maxCapacity;
  final String unit;

  factory InventoryItem.fromJson(Map<String, dynamic> json) {
    return InventoryItem(
      id: json['id'] as String? ?? '',
      name: json['name'] as String? ?? '',
      sku: json['sku'] as String? ?? '',
      category: json['category'] as String? ?? '',
      zoneId: json['zoneId'] as String?,
      quantity: json['quantity'] as int? ?? 0,
      minThreshold: json['minThreshold'] as int? ?? 0,
      maxCapacity: json['maxCapacity'] as int? ?? 0,
      unit: json['unit'] as String? ?? '',
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'id': id,
        'name': name,
        'sku': sku,
        'category': category,
        'zoneId': zoneId,
        'quantity': quantity,
        'minThreshold': minThreshold,
        'maxCapacity': maxCapacity,
        'unit': unit,
      };
}

class InventoryZone {
  const InventoryZone({required this.id, required this.name});

  factory InventoryZone.fromJson(Map<String, dynamic> json) {
    return InventoryZone(
      id: json['id'] as String? ?? '',
      name: json['name'] as String? ?? '',
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'id': id,
        'name': name,
      };

  final String id;
  final String name;
}

class InventoryMovement {
  const InventoryMovement({
    required this.id,
    required this.itemId,
    required this.movementType,
    required this.source,
    required this.quantityDelta,
    required this.quantityAfter,
    required this.timestamp,
    this.note,
  });

  final String id;
  final String itemId;
  final String movementType;
  final String source;
  final int quantityDelta;
  final int quantityAfter;
  final String timestamp;
  final String? note;

  factory InventoryMovement.fromJson(Map<String, dynamic> json) {
    return InventoryMovement(
      id: json['id'] as String? ?? '',
      itemId: json['itemId'] as String? ?? '',
      movementType: json['movementType'] as String? ?? '',
      source: json['source'] as String? ?? '',
      quantityDelta: json['quantityDelta'] as int? ?? 0,
      quantityAfter: json['quantityAfter'] as int? ?? 0,
      timestamp: json['timestamp'] as String? ?? '',
      note: json['note'] as String?,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'id': id,
        'itemId': itemId,
        'movementType': movementType,
        'source': source,
        'quantityDelta': quantityDelta,
        'quantityAfter': quantityAfter,
        'timestamp': timestamp,
        'note': note,
      };
}

class InventoryDevice {
  const InventoryDevice({
    required this.id,
    required this.deviceId,
    required this.name,
    required this.zoneId,
    required this.isActive,
    required this.lastSeenLabel,
  });

  final String id;
  final String deviceId;
  final String name;
  final String? zoneId;
  final bool isActive;
  final String lastSeenLabel;

  factory InventoryDevice.fromJson(Map<String, dynamic> json) {
    return InventoryDevice(
      id: json['id'] as String? ?? '',
      deviceId: json['deviceId'] as String? ?? '',
      name: json['name'] as String? ?? '',
      zoneId: json['zoneId'] as String?,
      isActive: json['isActive'] as bool? ?? false,
      lastSeenLabel: json['lastSeenLabel'] as String? ?? '',
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'id': id,
        'deviceId': deviceId,
        'name': name,
        'zoneId': zoneId,
        'isActive': isActive,
        'lastSeenLabel': lastSeenLabel,
      };
}

class ReportTrendPoint {
  const ReportTrendPoint({
    required this.label,
    required this.production,
    required this.sales,
    required this.losses,
    required this.graded,
    required this.collected,
    this.title = '',
    this.clean = 0,
    this.cracked = 0,
    this.dirty = 0,
  });

  final String label;
  final String title;
  final int production;
  final int sales;
  final int losses;
  final int graded;
  final int collected;
  final int clean;
  final int cracked;
  final int dirty;

  int get totalClassified => clean + cracked + dirty;
}

class ReportBreakdownRow {
  const ReportBreakdownRow({
    required this.label,
    required this.title,
    required this.good,
    required this.dirty,
    required this.cracked,
  });

  final String label;
  final String title;
  final int good;
  final int dirty;
  final int cracked;

  int get total => good + dirty + cracked;
}

enum AppRole { admin, worker, sales }

String appRoleName(AppRole role) {
  switch (role) {
    case AppRole.admin:
      return 'admin';
    case AppRole.sales:
      return 'sales';
    case AppRole.worker:
      return 'worker';
  }
}

AppRole appRoleFromName(String? name) {
  switch ((name ?? '').trim().toLowerCase()) {
    case 'admin':
      return AppRole.admin;
    case 'sales':
      return AppRole.sales;
    default:
      return AppRole.worker;
  }
}

/// Only this Gmail may use the admin dashboard (matches AUTH_ADMIN_EMAIL).
const String kSoleAdminEmail = 'katefaithr@gmail.com';

AppRole roleForEmail(String email, String? roleName) {
  final String normalized = email.trim().toLowerCase();
  if (normalized == kSoleAdminEmail) {
    return AppRole.admin;
  }
  final AppRole role = appRoleFromName(roleName);
  if (role == AppRole.admin) {
    return AppRole.worker;
  }
  return role;
}

class DemoUser {
  const DemoUser({
    required this.name,
    required this.email,
    required this.role,
    required this.assignedZone,
    this.phone,
    this.phoneMasked,
    this.otpChannel = 'gmail',
    this.emailVerified = false,
    this.disabled = false,
    this.passwordChangedAt,
  });

  factory DemoUser.fromJson(Map<String, dynamic> json) {
    final String email = '${json['email'] ?? ''}'.trim().toLowerCase();
    final String channel =
        '${json['otpChannel'] ?? 'gmail'}'.trim().toLowerCase();
    final String? phoneRaw = json['phone']?.toString().trim();
    final String? maskedRaw = json['phoneMasked']?.toString().trim();
    final String? changedRaw = json['passwordChangedAt']?.toString().trim();
    return DemoUser(
      name: '${json['name'] ?? ''}'.trim(),
      email: email,
      role: roleForEmail(email, json['role']?.toString()),
      assignedZone: '${json['assignedZone'] ?? 'Unassigned'}'.trim().isEmpty
          ? 'Unassigned'
          : '${json['assignedZone'] ?? 'Unassigned'}'.trim(),
      phone: (phoneRaw == null || phoneRaw.isEmpty) ? null : phoneRaw,
      phoneMasked: (maskedRaw == null || maskedRaw.isEmpty) ? null : maskedRaw,
      otpChannel: channel == 'sms' ? 'sms' : 'gmail',
      emailVerified: json['emailVerified'] == true,
      disabled: json['disabled'] == true,
      passwordChangedAt:
          (changedRaw == null || changedRaw.isEmpty) ? null : changedRaw,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
        'name': name,
        'email': email,
        'role': appRoleName(role),
        'assignedZone': assignedZone,
        'phone': phone,
        'phoneMasked': phoneMasked,
        'otpChannel': otpChannel,
        'emailVerified': emailVerified,
        'disabled': disabled,
        'passwordChangedAt': passwordChangedAt,
      };

  final String name;
  final String email;
  final AppRole role;
  final String assignedZone;
  final String? phone;
  final String? phoneMasked;
  final String otpChannel;
  final bool emailVerified;
  final bool disabled;
  final String? passwordChangedAt;

  bool get usesSmsOtp => otpChannel == 'sms';

  DemoUser copyWith({
    String? name,
    String? email,
    AppRole? role,
    String? assignedZone,
    String? phone,
    String? phoneMasked,
    String? otpChannel,
    bool? emailVerified,
    bool? disabled,
    String? passwordChangedAt,
  }) {
    return DemoUser(
      name: name ?? this.name,
      email: email ?? this.email,
      role: role ?? this.role,
      assignedZone: assignedZone ?? this.assignedZone,
      phone: phone ?? this.phone,
      phoneMasked: phoneMasked ?? this.phoneMasked,
      otpChannel: otpChannel ?? this.otpChannel,
      emailVerified: emailVerified ?? this.emailVerified,
      disabled: disabled ?? this.disabled,
      passwordChangedAt: passwordChangedAt ?? this.passwordChangedAt,
    );
  }
}

// ── Worker model classes ───────────────────────────────────────────────────

enum WorkerNotificationType { warning, success, info }

class WorkerNotification {
  WorkerNotification({
    required this.id,
    required this.title,
    required this.message,
    required this.type,
    required this.read,
    required this.route,
    this.actionLabel = 'Open',
    DateTime? createdAt,
  }) : createdAt = createdAt ?? DateTime.now();

  final String id;
  final String title;
  final String message;
  final WorkerNotificationType type;
  bool read;
  /// App route opened when the notification is tapped.
  final String route;
  final String actionLabel;
  final DateTime createdAt;
}

/// A single confirmed detection record returned from the backend /records endpoint.
class DetectionRecord {
  const DetectionRecord({
    required this.timestamp,
    required this.label,
    required this.confidence,
    required this.category,
    required this.weightGrams,
    required this.sizeClass,
    this.id = '',
    this.awaitingWeight = false,
    this.sizeClassRaw = '',
    this.evidenceFile = '',
    this.evidenceUrl = '',
    this.trackId = 0,
  });

  factory DetectionRecord.fromJson(Map<String, dynamic> json) {
    final double? rawW = (json['weightGrams'] as num?)?.toDouble();
    final double w = rawW ?? 0.0;
    final String sizeRawIn = (json['sizeClass'] as String? ?? '').trim();
    final String sizeLow = sizeRawIn.toLowerCase();
    final String lab = json['label'] as String? ?? '';
    final String cat = json['category'] as String? ?? '';
    final bool reject = _isRejectQuality(lab, cat);
    // Real grams always win — never stay "pending" after a successful /weight.
    final bool awaiting = !reject &&
        w < 5.0 &&
        (json['awaitingWeight'] == true ||
            sizeLow == 'pending' ||
            sizeLow == 'unsized');
    final String sizeRaw = w >= 5.0
        ? (sizeRawIn.isNotEmpty &&
                sizeLow != 'pending' &&
                sizeLow != 'unsized' &&
                sizeLow != 'n/a'
            ? sizeRawIn
            : '')
        : (sizeRawIn.isNotEmpty
            ? sizeRawIn
            : (awaiting ? 'pending' : (reject ? 'N/A' : 'N/A')));
    final String ts = json['timestamp'] as String? ?? '';
    final String rid = (json['id'] as String? ?? '').trim().isNotEmpty
        ? (json['id'] as String).trim()
        : 'cache-${ts}_$lab'.replaceAll(' ', '_');
    final String evidenceFile = (json['evidenceFile'] as String? ?? '').trim();
    String evidenceUrl = (json['evidenceUrl'] as String? ?? '').trim();
    if (evidenceUrl.isEmpty && evidenceFile.isNotEmpty) {
      evidenceUrl = '/evidence/$evidenceFile';
    }
    // Prefer farm sizeClass when present; else DevKit/backend gram lanes.
    // Never invent Medium for unweighed eggs.
    final EggSizeClass sized = w >= 5.0
        ? (sizeRaw.isNotEmpty
            ? AppState._sizeClassFromString(
                sizeRaw.toLowerCase(),
                fallback: EggSizeClass.fromGrams(w),
              )
            : EggSizeClass.fromGrams(w))
        : EggSizeClass.small;
    return DetectionRecord(
      id: rid,
      timestamp: ts,
      label: lab,
      confidence: (json['confidence'] as num?)?.toDouble() ?? 0.0,
      category: cat,
      weightGrams: w,
      sizeClass: sized,
      awaitingWeight: awaiting,
      sizeClassRaw: sizeRaw.isEmpty && w >= 5.0 ? sized.name : sizeRaw,
      evidenceFile: evidenceFile,
      evidenceUrl: evidenceUrl,
      trackId: (json['trackId'] as num?)?.toInt() ?? 0,
    );
  }

  static bool _isRejectQuality(String label, String category) {
    final String lab = label.toLowerCase();
    final String cat = category.toLowerCase();
    return cat.contains('cracked') ||
        cat.contains('dirty') ||
        (lab.contains('crack') && !lab.contains('no crack')) ||
        lab.contains('dirty') ||
        lab.contains('soil') ||
        lab.contains('stain');
  }

  final String id;
  final String timestamp;
  final String label;
  final double confidence;
  final String category;
  final double weightGrams;
  final EggSizeClass sizeClass;
  final bool awaitingWeight;
  final String sizeClassRaw;
  /// Local annotated still proving this egg's detection (tracker + class).
  final String evidenceFile;
  final String evidenceUrl;
  final int trackId;

  bool get hasEvidence =>
      evidenceFile.isNotEmpty || evidenceUrl.isNotEmpty;

  bool get isRejectQuality => _isRejectQuality(label, category);

  /// Clean egg still waiting for HX711. Rejects are never pending weight.
  /// Grams ≥ 5 always clear pending even if sizeClassRaw lagged as "pending".
  bool get isPendingWeight {
    if (isRejectQuality || weightGrams >= 5.0) {
      return false;
    }
    final String sizeLow = sizeClassRaw.toLowerCase();
    // Finalized Clean (N/A) is incomplete — not "waiting for scale".
    if (sizeLow == 'n/a' || sizeLow == 'na') {
      return false;
    }
    return awaitingWeight ||
        sizeLow == 'pending' ||
        sizeLow == 'unsized' ||
        weightGrams < 5.0;
  }

  /// Clean timed out / next-egg closed without grams — not full, not reject.
  bool get isIncompleteClean =>
      !isRejectQuality && !isPendingWeight && weightGrams < 5.0;

  /// True when this row has a real load-cell size (sellable by size).
  bool get hasSellableSize =>
      !isPendingWeight &&
      weightGrams >= 5.0 &&
      sizeClassRaw.toLowerCase() != 'n/a' &&
      sizeClassRaw.toLowerCase() != 'pending' &&
      sizeClassRaw.isNotEmpty;

  Map<String, dynamic> toJson() => <String, dynamic>{
        'id': id,
        'timestamp': timestamp,
        'label': label,
        'confidence': confidence,
        'category': category,
        'weightGrams': weightGrams,
        // Never invent Medium/Small without grams. Rejects / incomplete stay N/A.
        'sizeClass': weightGrams >= 5.0
            ? (sizeClassRaw.isNotEmpty &&
                    sizeClassRaw.toLowerCase() != 'pending' &&
                    sizeClassRaw.toLowerCase() != 'unsized'
                ? sizeClassRaw
                : sizeClass.name)
            : (isRejectQuality || isIncompleteClean
                ? (sizeClassRaw.isNotEmpty ? sizeClassRaw : 'N/A')
                : (sizeClassRaw.isNotEmpty ? sizeClassRaw : 'pending')),
        'awaitingWeight':
            isRejectQuality ? false : (awaitingWeight && weightGrams < 5.0),
        if (evidenceFile.isNotEmpty) 'evidenceFile': evidenceFile,
        if (evidenceUrl.isNotEmpty) 'evidenceUrl': evidenceUrl,
        if (trackId > 0) 'trackId': trackId,
      };
}

// ── Egg size classification (only four system sizes) ───────────────────────

enum EggSizeClass {
  small,
  medium,
  large,
  jumbo;

  /// Same lanes as DevKit / farm classify_size:
  ///   Small [47, 53) | Medium [53, 60) | Large [60, 70) | Jumbo ≥ 70
  static EggSizeClass fromGrams(double g) {
    if (g < 53.0) return EggSizeClass.small;
    if (g < 60.0) return EggSizeClass.medium;
    if (g < 70.0) return EggSizeClass.large;
    return EggSizeClass.jumbo;
  }

  /// Identity — system has only Small / Medium / Large / Jumbo.
  EggSizeClass get canonical => this;

  /// Short display label shown in badges and chips.
  String get label {
    switch (this) {
      case EggSizeClass.small:
        return 'Small';
      case EggSizeClass.medium:
        return 'Medium';
      case EggSizeClass.large:
        return 'Large';
      case EggSizeClass.jumbo:
        return 'Jumbo';
    }
  }

  /// Abbreviated code used in compact display (e.g. badge inside a card).
  String get code {
    switch (this) {
      case EggSizeClass.small:
        return 'SM';
      case EggSizeClass.medium:
        return 'MD';
      case EggSizeClass.large:
        return 'LG';
      case EggSizeClass.jumbo:
        return 'JMB';
    }
  }

  /// Gram range description for tooltips/detail views.
  String get rangeLabel {
    switch (this) {
      case EggSizeClass.small:
        return '47–52.9 g';
      case EggSizeClass.medium:
        return '53–59.9 g';
      case EggSizeClass.large:
        return '60–69.9 g';
      case EggSizeClass.jumbo:
        return '70–89.9 g';
    }
  }
}

class AppState extends ChangeNotifier {
  static const String _sessionStorageKey = 'egg_system.session_token';
  // Kept only in memory for email verify — never put passwords in route args.
  String? _pendingVerifyPassword;

  final AppThemeController themeController = AppThemeController();

  void setPendingVerifyPassword(String? password) {
    _pendingVerifyPassword = password;
  }

  String? takePendingVerifyPassword() {
    final String? value = _pendingVerifyPassword;
    _pendingVerifyPassword = null;
    return value;
  }

  String? get sessionToken => _sessionToken;

  Map<String, String> get _authHeaders {
    final String? token = _sessionToken;
    if (token == null || token.isEmpty || _isLocalSessionToken(token)) {
      return const <String, String>{};
    }
    return <String, String>{'Authorization': 'Bearer $token'};
  }

  DemoUser? _currentUser;
  String? _sessionToken;
  DateTime? _sessionExpiresAt;
  Timer? _sessionExpiryTimer;
  Timer? _sessionHeartbeatTimer;
  String backendBaseUrl = ApiConfig.initialUrl;
  late AuthApi _authApi = AuthApi(baseUrl: backendBaseUrl);

  /// Hosted web uses Cloudflare (Worker same-origin or tunnel). Never LAN http.
  String get liveInspectionBackendUrl {
    if (ApiConfig.isHostedHttpsWeb) {
      return ApiConfig.apiBaseUrl;
    }
    if (ApiConfig.isInsecureLanUrl(backendBaseUrl)) {
      return ApiConfig.farmTunnelUrl;
    }
    return backendBaseUrl.startsWith('https://')
        ? backendBaseUrl
        : ApiConfig.farmTunnelUrl;
  }

  /// Called after a live session is cleared so the UI can return to sign-in.
  VoidCallback? onUnauthenticated;

  // ── Live inspection ─────────────────────────────────────────────────────
  /// Calendar day (yyyy-MM-dd) that [liveGoodEggs]/crack/dirty belong to.
  /// When the date rolls, yesterday is archived and counters restart at 0.
  String liveCountersDate = '';
  int liveGoodEggs = 0;
  int liveCrackedEggs = 0;
  int liveDirtyEggs = 0;
  String liveInspectionStatus = 'Waiting for live inspection data';
  String liveLastLabel = 'N/A';
  double liveLastConfidence = 0.0;
  bool liveAwaitingWeight = false;
  bool liveLastIsReject = false;
  String livePendingEggId = '';
  bool liveInspectionConnected = false;
  /// True while the farm is in the fixed 5s Clean/Crack/Dirty scan window.
  bool liveScanning = false;
  double liveScanLeft = 0.0;
  double liveScanTotal = 5.0;

  double liveLastWeightGrams = 0.0;
  EggSizeClass liveLastSizeClass = EggSizeClass.medium;
  /// calibrated | uncalibrated | simulated — from backend /weight IoT path.
  String liveLastMeasurementStatus = 'uncalibrated';

  List<DetectionRecord> detectionRecords = const <DetectionRecord>[];

  /// After admin Reset, ignore cached board / max() until farm confirms zeros.
  bool _liveBoardHardReset = false;
  DateTime? _liveBoardHardResetAt;

  // ── Worker state ─────────────────────────────────────────────────────────
  /// Today's egg collection total (worker-editable via Production screen).
  int workerTodayCollection = 0;

  /// Contextual notifications for all roles (web + mobile).
  List<WorkerNotification> workerNotifications = <WorkerNotification>[];
  final Set<String> _notificationReadIds = <String>{};
  final Map<String, DateTime> _notificationSeenAt = <String, DateTime>{};

  int get workerUnreadCount =>
      workerNotifications.where((WorkerNotification n) => !n.read).length;

  int get workerDamagedCount => liveCrackedEggs + liveDirtyEggs;

  /// Mark all notifications as read (persisted for web + mobile).
  void markAllNotificationsRead() {
    for (final WorkerNotification n in workerNotifications) {
      n.read = true;
      _notificationReadIds.add(n.id);
      }
      notifyListeners();
    unawaited(OfflineStore.saveNotificationReadKeys(_notificationReadIds));
  }

  void markNotificationRead(String id) {
    if (id.trim().isEmpty) {
      return;
    }
    _notificationReadIds.add(id);
    for (final WorkerNotification n in workerNotifications) {
      if (n.id == id) {
        n.read = true;
      }
    }
    notifyListeners();
    unawaited(OfflineStore.saveNotificationReadKeys(_notificationReadIds));
  }

  Future<void> _loadNotificationReadState() async {
    final Set<String> keys = await OfflineStore.loadNotificationReadKeys();
    _notificationReadIds
      ..clear()
      ..addAll(keys);
    refreshOperationalNotifications();
  }

  int get _dirtyFromBoard {
    int fromRecords = 0;
    for (final DetectionRecord row in detectionRecords) {
      final String label = row.label.toLowerCase();
      final String category = row.category.toLowerCase();
      if (label.contains('dirty') || category.contains('dirty')) {
        fromRecords += 1;
      }
    }
    return liveDirtyEggs > fromRecords ? liveDirtyEggs : fromRecords;
  }

  /// Keep the notification tray filled from live farm signals (web + mobile).
  ///
  /// Routine status (camera waiting, live running, farm offline) is shown but
  /// never forces an unread badge. Only actionable alerts stay unread.
  void refreshOperationalNotifications({bool notify = true}) {
    final List<WorkerNotification> next = <WorkerNotification>[];
    void addNote(
      String id,
      String title,
      String message,
      WorkerNotificationType type, {
      required String route,
      String actionLabel = 'Open',
      bool actionable = false,
    }) {
      final bool wasRead = !actionable ||
          _notificationReadIds.contains(id) ||
          workerNotifications.any(
            (WorkerNotification n) => n.id == id && n.read,
          );
      if (!actionable) {
        _notificationReadIds.add(id);
      }
      final DateTime seenAt = _notificationSeenAt.putIfAbsent(
        id,
        DateTime.now,
      );
      next.add(
        WorkerNotification(
          id: id,
          title: title,
          message: message,
          type: type,
          read: wasRead,
          route: route,
          actionLabel: actionLabel,
          createdAt: seenAt,
        ),
      );
    }

    if (!backendReachable) {
      addNote(
        'farm_offline',
        'Farm offline',
        'Farm PC offline — start backend + tunnel for live inspection.',
        WorkerNotificationType.warning,
        route: AppPaths.dashboard,
        actionLabel: 'Open Home',
        actionable: true,
      );
    } else if (!liveInspectionConnected) {
      addNote(
        'cam_waiting',
        'Camera waiting',
        'Farm online. Waiting for ESP32-CAM — point at an egg to inspect.',
        WorkerNotificationType.info,
        route: AppPaths.dashboard,
        actionLabel: 'Open Live',
      );
    } else {
      final int dirty = _dirtyFromBoard;
      addNote(
        'live_running',
        'Live inspection',
        'Live inspection running: Good $liveGoodEggs · Cracked $liveCrackedEggs'
            '${dirty > 0 ? ' · Dirty $dirty' : ''}.',
        WorkerNotificationType.success,
        route: AppPaths.dashboard,
        actionLabel: 'Open Live',
      );
    }

    if (liveCrackedEggs > 0) {
      addNote(
        'cracked_$liveCrackedEggs',
        'Cracked eggs',
        '$liveCrackedEggs cracked egg(s) detected — check reject bin / QC.',
        WorkerNotificationType.warning,
        route: isSales ? AppPaths.sales : AppPaths.production,
        actionLabel: isSales ? 'Open Sales' : 'Open Production',
        actionable: true,
      );
    }

    final int dirtyCount = _dirtyFromBoard;
    if (dirtyCount > 0) {
      addNote(
        'dirty_$dirtyCount',
        'Dirty eggs',
        '$dirtyCount dirty egg(s) detected — review quality divert.',
        WorkerNotificationType.warning,
        route: isSales ? AppPaths.sales : AppPaths.production,
        actionLabel: isSales ? 'Open Sales' : 'Open Production',
        actionable: true,
      );
    }

    if (isAdmin && lowStockCount > 0) {
      addNote(
        'low_stock_$lowStockCount',
        'Low inventory',
        '$lowStockCount inventory item(s) are at or below threshold.',
        WorkerNotificationType.warning,
        route: AppPaths.inventory,
        actionLabel: 'Open Inventory',
        actionable: true,
      );
    }

    if (isSales && lowStockCount > 0) {
      addNote(
        'sales_low_stock_$lowStockCount',
        'Low tray stock',
        'Low tray stock on $lowStockCount item(s) — check with admin.',
        WorkerNotificationType.warning,
        route: AppPaths.sales,
        actionLabel: 'Open Sales',
        actionable: true,
      );
    }

    // Unread first, then read.
    next.sort((WorkerNotification a, WorkerNotification b) {
      if (a.read == b.read) {
        return 0;
      }
      return a.read ? 1 : -1;
    });
    workerNotifications = next;
    if (notify) {
      notifyListeners();
    }
  }

  Timer? _livePollingTimer;
  bool _metricsPollInFlight = false;
  DateTime? _lastRecordsPollAt;
  final http.Client _farmHttp = http.Client();
  /// Keep LIVE badge sticky for brief tunnel blips after camera was seen online.
  DateTime? _lastCameraLiveAt;
  Timer? _connectivityTimer;
  bool backendReachable = false;
  bool farmSyncPending = false;
  int eggPendingCount = 0;
  int eggSyncedCount = 0;
  List<IotEggReading> iotReadings = <IotEggReading>[];
  StreamSubscription<QuerySnapshot<Map<String, dynamic>>>? _iotSubscription;
  EggRecordStore? _eggStore;
  EggSyncEngine? _eggSync;
  Timer? _eggSyncTimer;

  AppState();

  String get connectionLabel {
    final String counts = '$eggPendingCount pending · $eggSyncedCount synced';
    if (backendReachable) {
      return eggPendingCount > 0
          ? 'Online — uploading egg records · $counts'
          : 'Online — $counts';
    }
    return 'Offline — egg records stay on this device · $counts';
  }

  DemoUser? get currentUser => _currentUser;
  bool get isAuthenticated =>
      _currentUser != null &&
      _sessionToken != null &&
      (_sessionExpiresAt == null ||
          _sessionExpiresAt!.isAfter(DateTime.now().toUtc()));
  bool get isAdmin {
    final DemoUser? user = _currentUser;
    if (user == null) {
      return false;
    }
    return user.role == AppRole.admin &&
        user.email.trim().toLowerCase() == kSoleAdminEmail;
  }

  bool get isSales {
    final DemoUser? user = _currentUser;
    if (user == null || isAdmin) {
      return false;
    }
    return user.role == AppRole.sales;
  }

  bool get isWorker {
    final DemoUser? user = _currentUser;
    if (user == null) {
      return false;
    }
    return !isAdmin && !isSales;
  }

  AppRole? get role {
    final DemoUser? user = _currentUser;
    if (user == null) {
      return null;
    }
    if (isAdmin) {
      return AppRole.admin;
    }
    if (isSales) {
      return AppRole.sales;
    }
    return AppRole.worker;
  }
  DateTime? get sessionExpiresAt => _sessionExpiresAt;

  void startLiveInspectionPolling({
    // 4 Mbps+ smooth motion cadence: 650ms on hosted HTTPS tunnel, 400ms on LAN/native.
    Duration? interval,
  }) {
    final Duration effectiveInterval = interval ??
        (ApiConfig.isHostedHttpsWeb
            ? const Duration(milliseconds: 650)
            : const Duration(milliseconds: 400));
    _livePollingTimer?.cancel();
    ensureDailyProductionRollover();
    unawaited(_pollLiveInspectionMetrics());
    _livePollingTimer = Timer.periodic(
      effectiveInterval,
      (_) {
        ensureDailyProductionRollover(persist: false);
        _pollLiveInspectionMetrics();
      },
    );
  }

  void stopLiveInspectionPolling() {
    _livePollingTimer?.cancel();
    _livePollingTimer = null;
  }

  Future<bool> _pullPublicStatus(String base) async {
    // Prefer /health — public through the Worker tunnel. /status needs auth on CF.
    http.Response response = await http
        .get(Uri.parse('$base/health'))
        .timeout(const Duration(seconds: 8));
    if (response.statusCode != 200 || response.body.isEmpty) {
      response = await http
          .get(Uri.parse('$base/live-status'))
          .timeout(const Duration(seconds: 6));
    }
    if (response.statusCode != 200 || response.body.isEmpty) {
      response = await http
        .get(Uri.parse('$base/status'))
          .timeout(const Duration(seconds: 4));
    }
    if (response.statusCode != 200 || response.body.isEmpty) {
      return false;
    }
    final Object? parsed = jsonDecode(response.body);
    if (parsed is! Map) {
      return false;
    }
    final Map<String, dynamic> data = Map<String, dynamic>.from(parsed);
    final bool hardwareOnline = data['hardwareOnline'] == true;
    // LIVE badge = fresh JPEG only. Heartbeat-only must NOT turn LIVE green
    // (that showed "Connecting camera…" with a green LIVE label).
    final int frameAgeMs = (data['frameAgeMs'] as num?)?.toInt() ?? 99999;
    // Keep CAM "online" through slow tunnel/internet — backend holds last frame.
    final bool frameFresh = data['frameLive'] == true || frameAgeMs < 45000;
    final bool cameraConnected = data['cameraConnected'] == true ||
        data['connected'] == true ||
        frameFresh ||
        frameAgeMs < 180000;
    final bool live = cameraConnected;
    if (live) {
      _lastCameraLiveAt = DateTime.now();
    }
    final double weight = (data['lastWeightGrams'] as num?)?.toDouble() ?? 0.0;
    final String meas =
        (data['lastMeasurementStatus'] as String? ?? liveLastMeasurementStatus)
            .toLowerCase();
    updateLiveInspection(
      goodEggs: data['goodEggs'] as int? ?? liveGoodEggs,
      crackedEggs: data['crackedEggs'] as int? ?? liveCrackedEggs,
      dirtyEggs: data['dirtyEggs'] as int? ?? liveDirtyEggs,
      status: live
          ? (frameFresh
              ? 'Camera online — waiting for egg'
              : 'Camera online — holding last frame')
          : (hardwareOnline
              ? 'ESP32 online — waiting for camera LAN frames'
              : 'Farm PC is online. Waiting for ESP32-CAM heartbeat.'),
      lastLabel: data['lastLabel'] as String? ?? liveLastLabel,
      lastConfidence:
          (data['lastConfidence'] as num?)?.toDouble() ?? liveLastConfidence,
      connected: live,
      lastWeightGrams: weight >= 5.0 ? weight : 0.0,
      lastSizeClass: weight >= 5.0
          ? EggSizeClass.fromGrams(weight)
          : liveLastSizeClass,
      lastMeasurementStatus: meas,
    );
    backendReachable = true;
    if (base != backendBaseUrl) {
      backendBaseUrl = base;
      _authApi = AuthApi(baseUrl: base);
    }
    return true;
  }

  bool get _cameraRecentlyLive {
    final DateTime? at = _lastCameraLiveAt;
    if (at == null) {
      return false;
    }
    return DateTime.now().difference(at) < const Duration(seconds: 45);
  }

  Future<void> _pollLiveInspectionMetrics() async {
    // Hosted LIVE board is public GET — keep polling even during brief auth gaps.
    if (_sessionToken == null && !ApiConfig.isHostedHttpsWeb) {
      return;
    }
    if (_metricsPollInFlight) {
      return;
    }
      _metricsPollInFlight = true;
    // Hosted HTTPS: farm tunnel only — workers.dev returns 429 and breaks LIVE.
    final List<String> urls = ApiConfig.isHostedHttpsWeb
        ? <String>[ApiConfig.apiBaseUrl]
        : <String>[backendBaseUrl];
    http.Response? metricsResp;
    http.Response? recordsResp;
    String? usedBase;
    try {
      for (final String base in urls) {
        try {
          // Hosted tunnel path is slower than LAN — 2s caused false "offline"
          // and empty boards (requests aborted → context canceled in cloudflared).
          final Duration timeout = ApiConfig.isHostedHttpsWeb
              ? const Duration(seconds: 8)
              : const Duration(seconds: 4);
          // Cache-bust so browsers/CDN never serve a stale empty board.
          final int bust = DateTime.now().millisecondsSinceEpoch;
          // Metrics every tick; throttle full /records to every 5s on 3 Mbps links
          // (recentRecords inside /metrics already delivers real-time live updates).
          final DateTime nowPoll = DateTime.now();
          final bool needRecords = _lastRecordsPollAt == null ||
              nowPoll.difference(_lastRecordsPollAt!) >=
                  const Duration(seconds: 5);
          final Future<http.Response> metricsFut = _farmHttp
              .get(
                Uri.parse('$base/metrics?_=$bust'),
                headers: _authHeaders,
              )
              .timeout(timeout);
          final Future<http.Response?>? recordsFut = needRecords
              ? _farmHttp
                  .get(
                    Uri.parse('$base/records?_=$bust'),
                    headers: _authHeaders,
                  )
                  .timeout(timeout)
                  .then<http.Response?>((http.Response r) => r)
                  .catchError((_) => null)
              : null;
          http.Response candidate;
          try {
            candidate = await metricsFut;
          } catch (_) {
            continue;
          }
          if (candidate.statusCode == 200 && candidate.body.isNotEmpty) {
            metricsResp = candidate;
            usedBase = base;
            if (recordsFut != null) {
              recordsResp = await recordsFut.timeout(
                const Duration(milliseconds: 1500),
                onTimeout: () => null,
              );
              if (recordsResp != null) {
                _lastRecordsPollAt = nowPoll;
              }
            }
            break;
          }
        } catch (_) {
          continue;
        }
      }

      // Local / offline session: still pull public /status if metrics blocked.
      if (metricsResp == null || usedBase == null) {
        try {
          if (await _pullPublicStatus(backendBaseUrl)) {
            return;
          }
        } catch (_) {}
        final bool iotUp = iotReadings.isNotEmpty;
        final bool keepLive = iotUp || _cameraRecentlyLive;
        updateLiveInspection(
          goodEggs: liveGoodEggs,
          crackedEggs: liveCrackedEggs,
          dirtyEggs: liveDirtyEggs,
          status: keepLive
              ? (liveInspectionStatus.isEmpty ||
                      liveInspectionStatus == 'Waiting for live inspection data'
                  ? 'Camera online — waiting for egg'
                  : liveInspectionStatus)
              : (backendReachable
                  ? 'System open. Waiting for ESP32-CAM (IoT can be offline).'
                  : 'System open. Farm PC offline — dashboard still works.'),
          lastLabel: liveLastLabel,
          lastConfidence: liveLastConfidence,
          connected: keepLive,
        );
        return;
      }

      // Always mark farm reachable when /metrics succeeds — even if the URL
      // already matched (hosted workers.dev). Old code only flipped the flag
      // on URL change, so the dashboard stayed "farm PC offline" forever.
      backendReachable = true;
      if (usedBase != backendBaseUrl) {
        backendBaseUrl = usedBase;
        _authApi = AuthApi(baseUrl: usedBase);
      }

      final Object? parsed = jsonDecode(metricsResp.body);
      if (parsed is! Map) {
        return;
      }
      final Map<String, dynamic> data = Map<String, dynamic>.from(parsed);

      final bool hardwareOnline = data['hardwareOnline'] == true;
      final int frameAgeMs = (data['frameAgeMs'] as num?)?.toInt() ?? 99999;
      final bool frameFresh = data['frameLive'] == true ||
          data['cameraConnected'] == true ||
          data['connected'] == true ||
          frameAgeMs < 180000;
      // LIVE badge = fresh picture only (not Wi-Fi heartbeat / sticky 45s).
      final bool live = frameFresh;
      if (live) {
        _lastCameraLiveAt = DateTime.now();
      }

      final double backendWeight =
          (data['lastWeightGrams'] as num?)?.toDouble() ?? 0.0;
      final bool awaitingWeight = data['awaitingWeight'] == true;
      final String pendingId =
          (data['pendingEggId'] as String? ?? '').trim();
      final String sizeRaw =
          (data['lastSizeClass'] as String? ?? '').trim().toLowerCase();
      // Trust the farm PC scale reading. 0 means empty bar / cleared.
      // Clean camera commit keeps weight at 0 until the pad reports grams.
      final double lastWeight =
          backendWeight >= 5.0 ? backendWeight : 0.0;
      final bool scanning = data['scanning'] == true;
      // Prefer farm sizeClass string (matches DevKit lanes); else from grams.
      final EggSizeClass lastSize = (!scanning && lastWeight >= 5.0)
          ? _sizeClassFromString(
              sizeRaw,
              fallback: EggSizeClass.fromGrams(lastWeight),
            )
          : liveLastSizeClass;
      final double scanLeft = (data['scanLeft'] as num?)?.toDouble() ?? 0.0;
      final double scanTotal =
          (data['scanTotal'] as num?)?.toDouble() ?? 5.0;
      String nextLabel = data['lastLabel'] as String? ?? liveLastLabel;
      // During the 5s scan, keep the HUD on Scanning — never flash a grade early.
      // Scanning wins over a stale awaitingWeight from the previous egg.
      if (scanning) {
        final double done =
            (scanTotal - scanLeft).clamp(0.0, scanTotal).toDouble();
        nextLabel = 'Scanning ${done.toStringAsFixed(1)}/${scanTotal.toStringAsFixed(0)}s';
      } else if (awaitingWeight) {
        final String pipeCam =
            (data['pipeCamera'] as String? ?? '').trim().toLowerCase();
        final String low = nextLabel.toLowerCase();
        if (nextLabel.isEmpty ||
            nextLabel == 'N/A' ||
            low == 'empty model' ||
            low.startsWith('scanning') ||
            low == 'egg') {
          if (pipeCam.contains('crack')) {
            nextLabel = 'Crack Egg';
          } else if (pipeCam.contains('dirty')) {
            nextLabel = 'Dirty Egg';
          } else {
            nextLabel = 'Clean Egg';
          }
        }
      }

      // Instant counts from farm /metrics (camera commit). Take max with Firebase
      // so a slow Firestore snapshot never rolls the UI backwards.
      final int mGood = data['goodEggs'] as int? ?? 0;
      final int mCrack = data['crackedEggs'] as int? ?? 0;
      final int mDirty = data['dirtyEggs'] as int? ?? 0;
      if (!_liveBoardHardReset && iotReadings.isNotEmpty) {
        _applyTodaysCountsFromIot(iotReadings);
      }
      // Also count Live Egg Records — backend restart can zero /metrics while
      // the board list is still on screen (cached / restored rows).
      // After admin Reset, trust farm metrics only so cached rows cannot revive.
      // fromBoard is TODAY-only — never let yesterday's rows refill analytics.
      final ({int good, int cracked, int dirty}) fromBoard =
          _countsFromDetectionRecords();
      final int useGood;
      final int useCrack;
      final int useDirty;
      if (_liveBoardHardReset) {
        // After day rollover / Reset: ignore farm cumulative totals until farm zeros.
        // Use today's board only so analytics stay at 0 for the new day.
        useGood = fromBoard.good;
        useCrack = fromBoard.cracked;
        useDirty = fromBoard.dirty;
        if (mGood == 0 &&
            mCrack == 0 &&
            mDirty == 0 &&
            (_liveBoardHardResetAt == null ||
                DateTime.now().difference(_liveBoardHardResetAt!) >
                    const Duration(seconds: 3))) {
          _liveBoardHardReset = false;
          _liveBoardHardResetAt = null;
        }
      } else {
        useGood = <int>[liveGoodEggs, mGood, fromBoard.good]
            .reduce((int a, int b) => a > b ? a : b);
        useCrack = <int>[liveCrackedEggs, mCrack, fromBoard.cracked]
            .reduce((int a, int b) => a > b ? a : b);
        useDirty = <int>[liveDirtyEggs, mDirty, fromBoard.dirty]
            .reduce((int a, int b) => a > b ? a : b);
      }
      String liveStatus =
          data['status'] as String? ?? 'Live inspection running';
      // Never keep a stale "waiting for weight" after the farm cleared the pipe.
      if (!awaitingWeight &&
          liveStatus.toLowerCase().contains('waiting for weight')) {
        liveStatus = live
            ? 'Camera online — waiting for egg'
            : 'Farm PC online — waiting for camera frames';
      }
      if (live &&
          (nextLabel.isEmpty ||
              nextLabel == 'N/A' ||
              liveStatus.toLowerCase() == 'running')) {
        liveStatus = 'Camera online — waiting for egg';
      }
      if (scanning) {
        liveStatus =
            'Scanning egg ${((scanTotal - scanLeft).clamp(0.0, scanTotal)).toStringAsFixed(1)}s / ${scanTotal.toStringAsFixed(0)}s';
      }
      updateLiveInspection(
        goodEggs: useGood,
        crackedEggs: useCrack,
        dirtyEggs: useDirty,
        status: live
            ? liveStatus
            : (awaitingWeight
                ? liveStatus
                : (hardwareOnline
                    ? 'ESP32 online — waiting for camera LAN frames'
                    : 'Farm PC is online. Waiting for ESP32-CAM heartbeat.')),
        lastLabel: nextLabel,
        lastConfidence:
            (data['lastConfidence'] as num?)?.toDouble() ?? liveLastConfidence,
        connected: live,
        lastWeightGrams: scanning ? 0.0 : lastWeight,
        lastSizeClass: lastSize,
        lastMeasurementStatus: scanning
            ? 'n/a'
            : (data['lastMeasurementStatus'] as String? ?? liveLastMeasurementStatus)
                .toLowerCase(),
        scanning: scanning,
        scanLeft: scanLeft,
        scanTotal: scanTotal,
        // Trust farm awaitingWeight only — sizeRaw==pending used to stick
        // Crack/Dirty (and timed-out Clean) on "waiting for weight" forever.
        awaitingWeight: scanning ? false : awaitingWeight,
        lastIsReject: scanning
            ? false
            : (data['lastIsReject'] == true ||
                (data['lastMeasurementStatus'] as String? ?? '')
                        .toLowerCase() ==
                    'reject' ||
                (data['weightDisplay'] as String? ?? '').toLowerCase() ==
                    'reject'),
        pendingEggId: scanning ? '' : pendingId,
      );

      // Farm-authored size/tray ledger — keeps Admin / Worker / Sales aligned.
      _applySortedLedger(data['sortedLedger']);

      // Prefer recentRecords inside /metrics — same tick as the camera commit.
      final Object? embedded = data['recentRecords'];
      bool boardApplied = false;
      if (embedded is List) {
        boardApplied = _applyServerDetectionRows(embedded);
      }
      final http.Response? records = recordsResp;
      if (!boardApplied &&
          records != null &&
          records.statusCode == 200 &&
          records.body.isNotEmpty) {
        final Object? raw = jsonDecode(records.body);
        if (raw is List) {
          boardApplied = _applyServerDetectionRows(raw);
        }
      }
      // Board rows can reveal Dirty labels after counts update — refresh tray.
      if (boardApplied) {
        refreshOperationalNotifications();
      }
    } catch (_) {
      final bool keepLive = iotReadings.isNotEmpty || _cameraRecentlyLive;
      updateLiveInspection(
        goodEggs: liveGoodEggs,
        crackedEggs: liveCrackedEggs,
        dirtyEggs: liveDirtyEggs,
        status: keepLive
            ? (liveInspectionStatus.isEmpty
                ? 'Camera online — waiting for egg'
                : liveInspectionStatus)
            : (backendReachable
                ? 'Farm PC is online. Waiting for ESP32-CAM heartbeat.'
                : 'Backend offline'),
        lastLabel: liveLastLabel,
        lastConfidence: liveLastConfidence,
        connected: keepLive,
      );
    } finally {
      _metricsPollInFlight = false;
    }
  }

  void updateLiveInspection({
    required int goodEggs,
    required int crackedEggs,
    required int dirtyEggs,
    required String status,
    required String lastLabel,
    required double lastConfidence,
    required bool connected,
    double lastWeightGrams = 0.0,
    EggSizeClass? lastSizeClass,
    String? lastMeasurementStatus,
    bool? awaitingWeight,
    bool? lastIsReject,
    String? pendingEggId,
    bool? scanning,
    double? scanLeft,
    double? scanTotal,
  }) {
    liveGoodEggs = goodEggs;
    liveCrackedEggs = crackedEggs;
    liveDirtyEggs = dirtyEggs;
    liveInspectionStatus = status;
    liveLastLabel = lastLabel;
    liveLastConfidence = lastConfidence;
    liveInspectionConnected = connected;
    liveLastWeightGrams = lastWeightGrams;
    liveLastSizeClass =
        lastSizeClass ?? EggSizeClass.fromGrams(lastWeightGrams);
    if (lastMeasurementStatus != null && lastMeasurementStatus.isNotEmpty) {
      liveLastMeasurementStatus = lastMeasurementStatus.toLowerCase();
    }
    if (awaitingWeight != null) {
      liveAwaitingWeight = awaitingWeight;
    }
    if (lastIsReject != null) {
      liveLastIsReject = lastIsReject;
    }
    if (lastWeightGrams >= 5.0) {
      liveLastIsReject = false;
    } else if (lastMeasurementStatus != null &&
        lastMeasurementStatus.toLowerCase() == 'reject') {
      liveLastIsReject = true;
      liveAwaitingWeight = false;
    }
    if (pendingEggId != null) {
      livePendingEggId = pendingEggId;
    }
    if (scanning != null) {
      liveScanning = scanning;
    }
    if (scanLeft != null) {
      liveScanLeft = scanLeft;
    }
    if (scanTotal != null && scanTotal > 0) {
      liveScanTotal = scanTotal;
    }
    // Push live IoT counts into production / grading / inventory so every
    // module (Dashboard → Reports) rebuilds from the same ledger.
    _propagateIotAcrossModules(notify: false);
    refreshOperationalNotifications(notify: false);
    notifyListeners();
  }

  /// One sync path: live egg → production ledger → grading → inventory stock.
  void _propagateIotAcrossModules({bool notify = true}) {
    ensureDailyProductionRollover(persist: false);
    _syncTodayProductionFromLive();
    reconcileLinkedEggStock();
    // Worker collection total tracks every detected egg today (piece count).
    final int todayPieces = liveGoodEggs + liveCrackedEggs + liveDirtyEggs;
    if (todayPieces > workerTodayCollection) {
      workerTodayCollection = todayPieces;
    }
    if (notify) {
      notifyListeners();
    }
  }

  /// Latest farm size buckets from `/metrics.sortedLedger` (weighed Good only).
  Map<String, int> _farmSizedGood = <String, int>{
    for (final String size in sellableEggSizes) size: 0,
  };

  /// Apply farm `/metrics.sortedLedger` so size + tray stock match the backend.
  void _applySortedLedger(Object? raw) {
    if (raw is! Map) {
      return;
    }
    final Map<String, dynamic> ledger = Map<String, dynamic>.from(raw);
    final Object? eggsBySize = ledger['eggsBySize'];
    if (eggsBySize is Map) {
      _farmSizedGood = <String, int>{
        for (final String size in sellableEggSizes)
          size: (eggsBySize[size] as num?)?.toInt() ?? 0,
      };
    }
    final int good = (ledger['goodEggs'] as num?)?.toInt() ?? 0;
    final int cracked = (ledger['crackedEggs'] as num?)?.toInt() ?? 0;
    final int dirty = (ledger['dirtyEggs'] as num?)?.toInt() ?? 0;
    final int total = (ledger['totalEggs'] as num?)?.toInt() ?? 0;
    if (!_liveBoardHardReset) {
      if (good > liveGoodEggs) {
        liveGoodEggs = good;
      }
      if (cracked > liveCrackedEggs) {
        liveCrackedEggs = cracked;
      }
      if (dirty > liveDirtyEggs) {
        liveDirtyEggs = dirty;
      }
      if (total > workerTodayCollection) {
        workerTodayCollection = total;
      }
    }
  }

  /// Map farm/size strings → Small | Medium | Large | Jumbo only.
  /// Old peewee/xl aliases collapse into Small/Jumbo (not system sizes).
  static EggSizeClass _sizeClassFromString(
    String raw, {
    required EggSizeClass fallback,
  }) {
    switch (raw.trim().toLowerCase()) {
      case 'small':
      case 's':
      case 'peewee': // legacy alias → Small
      case 'pw':
        return EggSizeClass.small;
      case 'medium':
      case 'med':
      case 'm':
        return EggSizeClass.medium;
      case 'large':
      case 'l':
        return EggSizeClass.large;
      case 'jumbo':
      case 'j':
      case 'extralarge': // legacy alias → Jumbo
      case 'extra large':
      case 'extra-large':
      case 'xl':
      case 'x-large':
        return EggSizeClass.jumbo;
      default:
        return fallback;
    }
  }

  /// Reset today's live counts: farm /reset + delete today's Firestore eggs.
  /// Returns true when the farm accepted the reset (or local clear completed).
  Future<bool> resetCounters() async {
    _liveBoardHardReset = true;
    _liveBoardHardResetAt = DateTime.now();
    bool farmOk = false;
    final Uri endpoint = Uri.parse('$liveInspectionBackendUrl/reset');
    try {
      final http.Response response = await http
          .post(
            endpoint,
            headers: <String, String>{
              ..._authHeaders,
              'Content-Type': 'application/json',
            },
          )
          .timeout(const Duration(seconds: 15));
      farmOk = response.statusCode >= 200 && response.statusCode < 300;
    } catch (_) {
      // Local + Firestore clear still runs below.
    }
    await _deleteTodaysFirestoreEggs();
    detectionRecords = const <DetectionRecord>[];
    iotReadings = <IotEggReading>[];
    await OfflineStore.clearLiveDetections();
    // Drop today's live production rollup so the week chart also resets.
    productionRecords = productionRecords
        .where((ProductionRecord r) => r.id != 'live-inspection-today')
        .toList();
    // Drop auto live stock / waste rows for the reset day; keep manual history.
    gradingRecords = gradingRecords
        .where((GradingRecord r) => !r.id.startsWith('auto-'))
        .toList();
    liveCountersDate = _isoDate(DateTime.now());
    workerTodayCollection = 0;
    updateLiveInspection(
      goodEggs: 0,
      crackedEggs: 0,
      dirtyEggs: 0,
      status: 'Day counters reset',
      lastLabel: 'N/A',
      lastConfidence: 0.0,
      connected: liveInspectionConnected,
      lastWeightGrams: 0.0,
      lastSizeClass: EggSizeClass.medium,
      awaitingWeight: false,
      lastIsReject: false,
      pendingEggId: '',
    );
    reconcileLinkedEggStock();
    await persistFarm(clearLiveBoard: true);
    notifyListeners();
    return farmOk;
  }

  /// Merge farm board rows into UI state. Returns true when rows were applied.
  bool _applyServerDetectionRows(List<dynamic> raw) {
    final List<DetectionRecord> next = raw
        .whereType<Map>()
        .map(
          (Map<dynamic, dynamic> row) => DetectionRecord.fromJson(
            Map<String, dynamic>.from(row),
          ),
        )
        .toList();
    // Admin Reset: always accept the farm's empty board (do not rehydrate).
    if (next.isEmpty && _liveBoardHardReset) {
      detectionRecords = const <DetectionRecord>[];
      notifyListeners();
      return true;
    }
    // Never wipe a full board with []. Only Reset clears the list.
    if (next.isEmpty && detectionRecords.isNotEmpty) {
      unawaited(_rehydrateFarmRecords());
      return false;
    }
    if (next.isEmpty) {
      return false;
    }
    if (_liveBoardHardReset) {
      // After day/manual reset: keep prior-day detections for calendar history.
      // Only replace/merge today's board from the farm.
      final String today = _isoDate(DateTime.now());
      final List<DetectionRecord> history = detectionRecords.where(
        (DetectionRecord row) {
          final DateTime? parsed = DateTime.tryParse(row.timestamp)?.toLocal();
          if (parsed == null) {
            return true;
          }
          return _isoDate(parsed) != today;
        },
      ).toList();
      detectionRecords = next.isEmpty
          ? history
          : _mergeDetectionRecords(history, next);
      if (next.isNotEmpty) {
        _liveBoardHardReset = false;
        _liveBoardHardResetAt = null;
      }
      reconcileLinkedEggStock();
      notifyListeners();
      unawaited(_persistLiveDetectionsOnly());
      unawaited(_rememberDetections(raw));
      return true;
    }
    final int before = detectionRecords.length;
    final String beforeTop =
        detectionRecords.isEmpty ? '' : detectionRecords.first.id;
    detectionRecords = _mergeDetectionRecords(detectionRecords, next);
    final ({int good, int cracked, int dirty}) boardCounts =
        _countsFromDetectionRecords();
    if (boardCounts.good > liveGoodEggs) {
      liveGoodEggs = boardCounts.good;
    }
    if (boardCounts.cracked > liveCrackedEggs) {
      liveCrackedEggs = boardCounts.cracked;
    }
    if (boardCounts.dirty > liveDirtyEggs) {
      liveDirtyEggs = boardCounts.dirty;
    }
    _syncTodayProductionFromLive();
    reconcileLinkedEggStock();
    unawaited(_persistLiveDetectionsOnly());
    // Only reinforce pending HUD when the farm /metrics tick already says
    // awaitingWeight. Stale board/cache rows used to resurrect
    // "Clean recorded — waiting for weight" after the scale pipe cleared.
    if (liveAwaitingWeight) {
      DetectionRecord? pending;
      for (final DetectionRecord row in detectionRecords) {
        if (row.isPendingWeight) {
          pending = row;
          break;
        }
      }
      if (pending != null) {
        if (livePendingEggId.isEmpty) {
          livePendingEggId = pending.id.isNotEmpty
              ? pending.id
              : pending.timestamp;
        }
        final String pl = pending.label.trim();
        final String lowLab = liveLastLabel.toLowerCase();
        if (liveLastLabel.isEmpty ||
            liveLastLabel == 'N/A' ||
            lowLab == 'empty model' ||
            lowLab == 'scanning') {
          liveLastLabel = pl.toLowerCase().contains('egg')
              ? pl
              : (pl.isEmpty ? 'Clean Egg' : '$pl Egg');
        }
        if (liveLastConfidence < 1.0) {
          liveLastConfidence = pending.confidence;
        }
        if (liveLastWeightGrams < 5.0) {
          liveLastWeightGrams = 0.0;
        }
        if (!liveInspectionStatus.toLowerCase().contains('waiting for weight')) {
          liveInspectionStatus =
              '${pending.label} recorded — waiting for weight';
        }
      }
    } else if (liveInspectionStatus.toLowerCase().contains('waiting for weight')) {
      liveInspectionStatus = liveInspectionConnected
          ? 'Camera online — waiting for egg'
          : (backendReachable
              ? 'Farm PC online — waiting for camera frames'
              : liveInspectionStatus);
    }
    notifyListeners();
    if (detectionRecords.isNotEmpty) {
      unawaited(persistFarm(markDirty: false, notify: false));
    }
    unawaited(_rememberDetections(raw));
    final bool changed = detectionRecords.length != before ||
        (detectionRecords.isNotEmpty && detectionRecords.first.id != beforeTop);
    return changed || next.isNotEmpty;
  }

  List<DetectionRecord> _mergeDetectionRecords(
    List<DetectionRecord> local,
    List<DetectionRecord> remote,
  ) {
    final Map<String, DetectionRecord> byId = <String, DetectionRecord>{};
    for (final DetectionRecord row in <DetectionRecord>[...local, ...remote]) {
      final String key = row.id.isNotEmpty
          ? row.id
          : 'cache-${row.timestamp}_${row.label}'.replaceAll(' ', '_');
      final DetectionRecord? prev = byId[key];
      if (prev == null) {
        byId[key] = row;
        continue;
      }
      // Prefer the row that already has real grams.
      if (row.weightGrams >= 5.0 && prev.weightGrams < 5.0) {
        byId[key] = row;
      } else if (row.weightGrams < 5.0 && prev.weightGrams >= 5.0) {
        byId[key] = prev;
      } else if (!row.awaitingWeight && prev.awaitingWeight) {
        // Farm cleared pending — never resurrect "waiting for weight" from cache.
        byId[key] = row;
      } else if (row.awaitingWeight && !prev.awaitingWeight) {
        byId[key] = prev;
      } else {
        byId[key] = row;
      }
    }
    final List<DetectionRecord> merged = byId.values.toList()
      ..sort((DetectionRecord a, DetectionRecord b) =>
          b.timestamp.compareTo(a.timestamp));
    // Collapse duplicate trackId (>0) to one egg — prefer real grams.
    final Map<int, DetectionRecord> byTrack = <int, DetectionRecord>{};
    final List<DetectionRecord> deduped = <DetectionRecord>[];
    for (final DetectionRecord row in merged) {
      if (row.trackId <= 0) {
        deduped.add(row);
        continue;
      }
      final DetectionRecord? prev = byTrack[row.trackId];
      if (prev == null) {
        byTrack[row.trackId] = row;
        continue;
      }
      if (row.weightGrams >= 5.0 && prev.weightGrams < 5.0) {
        byTrack[row.trackId] = row;
      } else if (row.isRejectQuality && !prev.isRejectQuality) {
        byTrack[row.trackId] = row;
      } else if (!row.awaitingWeight && prev.awaitingWeight) {
        byTrack[row.trackId] = row;
      }
      // else keep prev (newer already first)
    }
    deduped.addAll(byTrack.values);
    deduped.sort((DetectionRecord a, DetectionRecord b) =>
        b.timestamp.compareTo(a.timestamp));
    // Keep ~30 days of egg history for calendar day views across modules.
    if (deduped.length > 3000) {
      return deduped.sublist(0, 3000);
    }
    return deduped;
  }

  Future<void> _persistLiveDetectionsOnly() async {
    // Live board is persisted by the farm backend → Firebase (farm_live/board).
  }

  int _detectionCountForDate(String isoDay) {
    int n = 0;
    for (final DetectionRecord row in detectionRecords) {
      final DateTime? parsed = DateTime.tryParse(row.timestamp)?.toLocal();
      if (parsed == null) {
        continue;
      }
      if (_isoDate(parsed) == isoDay) {
        n += 1;
      }
    }
    return n;
  }

  int get liveProductionToday =>
      liveGoodEggs + liveCrackedEggs + liveDirtyEggs;

  /// If the calendar day changed: archive yesterday's production, then zero live counters.
  void ensureDailyProductionRollover({bool persist = true}) {
    final String today = _isoDate(DateTime.now());
    final ProductionRecord? liveRow = _liveProductionRow();

    // Stale live row dated before today → archive then continue as new day.
    if (liveRow != null &&
        liveRow.date.isNotEmpty &&
        liveRow.date != today &&
        liveRow.count > 0) {
      _archiveLiveProductionDay(liveRow.date, liveRow.count);
      _freezeAutoGradingForDay(liveRow.date);
      productionRecords = productionRecords
          .where((ProductionRecord r) => r.id != 'live-inspection-today')
          .toList();
    }

    if (liveCountersDate.isEmpty) {
      // First boot after upgrade: if counters look like an old day, zero them.
      // Keep dated archives / detection history for the calendar.
      if (liveRow != null &&
          liveRow.date.isNotEmpty &&
          liveRow.date != today) {
        _freezeAutoGradingForDay(liveRow.date);
        _zeroLiveDayCounters(today, persist: persist);
        return;
      }
      liveCountersDate = today;
      // Align live-inspection-today date stamp to today without wiping same-day eggs.
      if (liveProductionToday > 0) {
        _syncTodayProductionFromLive();
      }
      return;
    }
    if (liveCountersDate == today) {
      return;
    }

    final String previousDay = liveCountersDate;
    final int archived = <int>[
      liveRow?.count ?? 0,
      liveProductionToday,
      _detectionCountForDate(previousDay),
    ].reduce((int a, int b) => a > b ? a : b);
    if (archived > 0) {
      _archiveLiveProductionDay(previousDay, archived);
    }
    // Freeze IoT auto grading into permanent history before counters hit 0.
    _freezeAutoGradingForDay(previousDay);
    _zeroLiveDayCounters(today, persist: persist);
  }

  /// Turn live `auto-*` rows into permanent `hist-*` rows for calendar history.
  void _freezeAutoGradingForDay(String day) {
    if (day.isEmpty) {
      return;
    }
    final List<GradingRecord> frozen = <GradingRecord>[];
    final List<GradingRecord> keep = <GradingRecord>[];
    for (final GradingRecord row in gradingRecords) {
      if (row.id.startsWith('hist-')) {
        keep.add(row);
        continue;
      }
      if (row.id.startsWith('auto-') && (row.date == day || row.date.isEmpty)) {
        if (row.quantity <= 0) {
          continue;
        }
        frozen.add(
          GradingRecord(
            id: 'hist-$day-${row.quality}-${row.size}',
            date: day,
            time: 'Archived',
            batchId: 'SMARTSORT',
            size: row.size,
            quality: row.quality,
            quantity: row.quantity,
            gradedBy: 'SmartSort',
          ),
        );
        continue;
      }
      if (!row.id.startsWith('auto-')) {
        keep.add(row);
      }
    }
    // Prefer larger qty if hist id already exists.
    final Map<String, GradingRecord> byId = <String, GradingRecord>{
      for (final GradingRecord row in keep) row.id: row,
    };
    for (final GradingRecord row in frozen) {
      final GradingRecord? prev = byId[row.id];
      if (prev == null || row.quantity > prev.quantity) {
        byId[row.id] = row;
      }
    }
    gradingRecords = byId.values.toList();
  }

  void _zeroLiveDayCounters(String today, {required bool persist}) {
    productionRecords = productionRecords
        .where((ProductionRecord r) => r.id != 'live-inspection-today')
        .toList();
    // Drop only live auto rows — hist-* + manual grading stay for calendars.
    gradingRecords = gradingRecords
        .where((GradingRecord r) => !r.id.startsWith('auto-'))
        .toList();
    liveGoodEggs = 0;
    liveCrackedEggs = 0;
    liveDirtyEggs = 0;
    workerTodayCollection = 0;
    liveAwaitingWeight = false;
    livePendingEggId = '';
    liveLastLabel = 'N/A';
    liveLastConfidence = 0;
    liveLastWeightGrams = 0;
    liveInspectionStatus = 'New day — counters at 0 (history saved)';
    liveCountersDate = today;
    // Clear only *today* board rows locally; keep prior days for calendar.
    detectionRecords = detectionRecords.where((DetectionRecord row) {
      final DateTime? parsed = DateTime.tryParse(row.timestamp)?.toLocal();
      if (parsed == null) {
        return true;
      }
      return _isoDate(parsed) != today;
    }).toList();
    _liveBoardHardReset = true;
    _liveBoardHardResetAt = DateTime.now();
    unawaited(_postFarmDayResetQuiet());
    if (persist) {
      unawaited(persistFarm(clearLiveBoard: false));
    }
    notifyListeners();
  }

  ProductionRecord? _liveProductionRow() {
    for (final ProductionRecord row in productionRecords) {
      if (row.id == 'live-inspection-today') {
        return row;
      }
    }
    return null;
  }

  void _archiveLiveProductionDay(String day, int count) {
    if (day.isEmpty || count <= 0) {
      return;
    }
    final String archiveId = 'live-day-$day';
    final List<ProductionRecord> next = productionRecords
        .where(
          (ProductionRecord r) =>
              r.id != archiveId && r.id != 'live-inspection-today',
        )
        .toList();
    next.insert(
      0,
      ProductionRecord(
        id: archiveId,
        date: day,
        timeSlot: 'Full day',
        source: 'ESP32-CAM',
        count: count,
        method: 'IoT',
      ),
    );
    productionRecords = next;
  }

  Future<void> _postFarmDayResetQuiet() async {
    try {
      await http
          .post(
            Uri.parse('$liveInspectionBackendUrl/reset'),
            headers: <String, String>{
              ..._authHeaders,
              'Content-Type': 'application/json',
            },
          )
          .timeout(const Duration(seconds: 8));
    } catch (_) {}
  }

  /// Keep the week production chart in sync with Live Egg Records / counts.
  void _syncTodayProductionFromLive() {
    ensureDailyProductionRollover(persist: false);
    final String today = _isoDate(DateTime.now());
    final int boardToday = _detectionCountForDate(today);
    final int liveTotal = liveProductionToday;
    final int total =
        boardToday > liveTotal ? boardToday : liveTotal;
    const String liveId = 'live-inspection-today';
    final List<ProductionRecord> next = productionRecords
        .where((ProductionRecord r) => r.id != liveId)
        .toList();
    if (total <= 0) {
      productionRecords = next; // keep today empty in the ledger
      return;
    }
    next.insert(
      0,
      ProductionRecord(
        id: liveId,
        date: today,
        timeSlot: 'Live inspection',
        source: 'ESP32-CAM',
        count: total,
        method: 'IoT',
      ),
    );
    productionRecords = next;
  }

  int productionTotalForDate(DateTime day) {
    final String iso = _isoDate(day);
    final String today = _isoDate(DateTime.now());
    // Today = live counters only (start at 0 each morning).
    if (iso == today) {
      final int live = liveProductionToday;
      final int boardToday = _detectionCountForDate(today);
      return live > boardToday ? live : boardToday;
    }
    // Past days = saved production records for that date (calendar history).
    int saved = 0;
    for (final ProductionRecord record in productionRecords) {
      if (record.date != iso) {
        continue;
      }
      if (record.id == 'live-inspection-today') {
        continue; // never attribute live row to a past day
      }
      if (record.count > saved) {
        saved = record.count;
      }
    }
    final int boardThatDay = _detectionCountForDate(iso);
    return saved > boardThatDay ? saved : boardThatDay;
  }

  int salesEggCountForDate(DateTime day) {
    final String iso = _isoDate(day);
    return eggSales
        .where((EggSale s) => _saleDayIso(s) == iso)
        .fold<int>(0, (int sum, EggSale s) => sum + s.eggCount);
  }

  double salesRevenueForDate(DateTime day) {
    final String iso = _isoDate(day);
    return eggSales
        .where((EggSale s) => _saleDayIso(s) == iso)
        .fold<double>(0, (double sum, EggSale s) => sum + s.total);
  }

  int damagedCountForDate(DateTime day) {
    final String iso = _isoDate(day);
    final String today = _isoDate(DateTime.now());
    if (iso == today) {
      return liveCrackedEggs + liveDirtyEggs;
    }
    int cracked = 0;
    int dirty = 0;
    for (final DetectionRecord row in detectionRecords) {
      final DateTime? parsed = DateTime.tryParse(row.timestamp)?.toLocal();
      if (parsed == null || _isoDate(parsed) != iso) {
        continue;
      }
      final String low = '${row.label} ${row.category}'.toLowerCase();
      if (low.contains('crack')) {
        cracked += 1;
      } else if (low.contains('dirty') ||
          low.contains('soil') ||
          low.contains('stain')) {
        dirty += 1;
      }
    }
    for (final GradingRecord row in gradingRecords) {
      if (row.date != iso) {
        continue;
      }
      final String q = row.quality.toLowerCase();
      if (q.contains('crack')) {
        cracked += row.quantity;
      } else if (q.contains('dirt')) {
        dirty += row.quantity;
      }
    }
    return cracked + dirty;
  }

  Future<void> _rehydrateFarmRecords() async {
    if (detectionRecords.isEmpty) {
      return;
    }
    try {
      final Uri endpoint =
          Uri.parse('$liveInspectionBackendUrl/records/restore');
      await http
          .post(
            endpoint,
            headers: <String, String>{
              ..._authHeaders,
              'Content-Type': 'application/json',
            },
            body: jsonEncode(<String, dynamic>{
              'records': detectionRecords
                  .map((DetectionRecord r) => r.toJson())
                  .toList(),
            }),
          )
          .timeout(const Duration(seconds: 10));
    } catch (_) {}
  }

  Future<void> _deleteTodaysFirestoreEggs() async {
    if (Firebase.apps.isEmpty) {
      return;
    }
    try {
      final DateTime now = DateTime.now().toUtc();
      final DateTime start = DateTime.utc(now.year, now.month, now.day);
      final QuerySnapshot<Map<String, dynamic>> snap =
          await FirebaseFirestore.instance.collection('egg_readings').limit(300).get();
      WriteBatch? batch;
      int n = 0;
      for (final QueryDocumentSnapshot<Map<String, dynamic>> doc in snap.docs) {
        final IotEggReading reading = IotEggReading.fromDoc(doc);
        if (reading.createdAt.isBefore(start)) {
          continue;
        }
        batch ??= FirebaseFirestore.instance.batch();
        batch.delete(doc.reference);
        n += 1;
        if (n >= 400) {
          break;
        }
      }
      if (batch != null && n > 0) {
        await batch.commit();
      }
    } catch (_) {}
  }

  /// Live board counts for one calendar day only (default = today).
  /// Never mix yesterday into today's analytics.
  ({int good, int cracked, int dirty}) _countsFromDetectionRecords({
    String? isoDay,
  }) {
    final String day = isoDay ?? _isoDate(DateTime.now());
    int good = 0;
    int cracked = 0;
    int dirty = 0;
    for (final DetectionRecord row in detectionRecords) {
      final DateTime? parsed = DateTime.tryParse(row.timestamp)?.toLocal();
      if (parsed == null || _isoDate(parsed) != day) {
        continue;
      }
      final String cat = row.category.toLowerCase();
      final String lab = row.label.toLowerCase();
      final bool isCrack = cat == 'crackedeggs' ||
          (lab.contains('crack') && !lab.contains('no crack'));
      final bool isDirty = !isCrack &&
          (cat == 'dirtyeggs' ||
              lab.contains('dirty') ||
              lab.contains('soil') ||
              lab.contains('stain'));
      if (isCrack) {
        cracked += 1;
      } else if (isDirty) {
        dirty += 1;
      } else {
        good += 1;
      }
    }
    return (good: good, cracked: cracked, dirty: dirty);
  }

  void _applyTodaysCountsFromIot(List<IotEggReading> readings) {
    final DateTime now = DateTime.now().toUtc();
    final DateTime start = DateTime.utc(now.year, now.month, now.day);
    int good = 0;
    int cracked = 0;
    int dirty = 0;
    for (final IotEggReading r in readings) {
      if (r.createdAt.isBefore(start)) {
        continue;
      }
      final String g = r.displayGrade.toLowerCase();
      final String raw =
          '${r.grade} ${r.cameraResult ?? ''}'.toLowerCase();
      if (g == 'cracked' ||
          (raw.contains('crack') && !raw.contains('no crack'))) {
        cracked += 1;
      } else if (g == 'dirty' ||
          raw.contains('dirty') ||
          raw.contains('soil') ||
          raw.contains('stain')) {
        dirty += 1;
      } else if (g == 'good' ||
          raw.contains('good') ||
          raw.contains('clean') ||
          raw.contains('no crack')) {
        good += 1;
      }
    }
    // Never let a late/empty Firestore snapshot roll farm /metrics backwards.
    // Clean pending eggs often hit the board before egg_readings syncs.
    if (good > liveGoodEggs) {
      liveGoodEggs = good;
    }
    if (cracked > liveCrackedEggs) {
      liveCrackedEggs = cracked;
    }
    if (dirty > liveDirtyEggs) {
      liveDirtyEggs = dirty;
    }
  }

  List<ProductionRecord> productionRecords = <ProductionRecord>[];

  List<GradingRecord> gradingRecords = <GradingRecord>[];
  List<EggSale> eggSales = <EggSale>[];

  /// Hard-deleted sale ids — kept so shared-farm merge cannot resurrect them.
  Set<String> deletedEggSaleIds = <String>{};

  /// Calendar day (yyyy-MM-dd) when admin last set trays available for sale.
  String todayTrayStockDate = '';
  int todayTrayStockSet = 0;

  final List<GradingSummary> gradingSummary = const <GradingSummary>[
    GradingSummary(label: 'Good', quantity: 0, color: Colors.green),
    GradingSummary(label: 'Cracked', quantity: 0, color: Colors.orange),
    GradingSummary(label: 'Rejected', quantity: 0, color: Colors.red),
  ];

  List<InventoryItem> inventoryItems = const <InventoryItem>[
    InventoryItem(
      id: 'inv-egg-a',
      name: 'Grade A Eggs',
      sku: 'EGG-A-001',
      category: 'Sellable Eggs',
      zoneId: 'zone-cold-1',
      quantity: 0,
      minThreshold: 0,
      maxCapacity: 4000,
      unit: 'eggs',
    ),
    InventoryItem(
      id: 'inv-egg-b',
      name: 'Grade B Eggs',
      sku: 'EGG-B-002',
      category: 'Sellable Eggs',
      zoneId: 'zone-cold-1',
      quantity: 0,
      minThreshold: 0,
      maxCapacity: 2600,
      unit: 'eggs',
    ),
    InventoryItem(
      id: 'inv-cracked',
      name: 'Cracked Eggs',
      sku: 'EGG-C-010',
      category: 'Non-Sellable',
      zoneId: 'zone-qc',
      quantity: 0,
      minThreshold: 0,
      maxCapacity: 900,
      unit: 'eggs',
    ),
    InventoryItem(
      id: 'inv-reject',
      name: 'Rejected Eggs',
      sku: 'EGG-R-015',
      category: 'Waste',
      zoneId: 'zone-qc',
      quantity: 0,
      minThreshold: 0,
      maxCapacity: 250,
      unit: 'eggs',
    ),
    InventoryItem(
      id: 'inv-trays',
      name: 'Trays',
      sku: 'SUP-TRAY-020',
      category: 'Packaging',
      zoneId: 'zone-pack',
      quantity: 0,
      minThreshold: 0,
      maxCapacity: 400,
      unit: 'trays',
    ),
  ];

  List<InventoryZone> inventoryZones = const <InventoryZone>[
    InventoryZone(id: 'zone-cold-1', name: 'Cold Room 1'),
    InventoryZone(id: 'zone-pack', name: 'Packing Area'),
    InventoryZone(id: 'zone-qc', name: 'Quality Control'),
  ];

  List<InventoryMovement> inventoryMovements = const <InventoryMovement>[];

  List<InventoryDevice> inventoryDevices = const <InventoryDevice>[];

  String _saleDayIso(EggSale sale) {
    final DateTime? parsed = DateTime.tryParse(sale.createdAt);
    if (parsed == null) {
      return '';
    }
    return _isoDate(parsed.toLocal());
  }

  int get todaySalesEggCount {
    final String today = _isoDate(DateTime.now());
    return eggSales
        .where((EggSale s) => _saleDayIso(s) == today)
        .fold<int>(0, (int sum, EggSale s) => sum + s.eggCount);
  }

  double get todaySalesRevenue {
    final String today = _isoDate(DateTime.now());
    return eggSales
        .where((EggSale s) => _saleDayIso(s) == today)
        .fold<double>(0, (double sum, EggSale s) => sum + s.total);
  }

  List<ReportTrendPoint> reportTrendPointsForRange(
    DateTime start,
    DateTime end,
  ) {
    final DateTime now = DateTime.now();
    final DateTime today = DateTime(now.year, now.month, now.day);
    DateTime cursor = DateTime(start.year, start.month, start.day);
    final DateTime last = DateTime(end.year, end.month, end.day);
    if (last.isBefore(cursor)) {
      return <ReportTrendPoint>[];
    }
    final List<ReportTrendPoint> points = <ReportTrendPoint>[];
    while (!cursor.isAfter(last)) {
      final String iso = _isoDate(cursor);
      final int produced = productionRecords
          .where((ProductionRecord r) => r.date == iso)
          .fold<int>(0, (int s, ProductionRecord r) => s + r.count);
      final int sold = eggSales
          .where((EggSale s) => _saleDayIso(s) == iso)
          .fold<int>(0, (int s, EggSale sale) => s + sale.eggCount);
      final int graded = gradingRecords
          .where((GradingRecord r) => r.date == iso)
          .fold<int>(0, (int s, GradingRecord r) => s + r.quantity);
      final int crackedGraded = gradingRecords
          .where(
            (GradingRecord r) =>
                r.date == iso && r.quality.toLowerCase().contains('crack'),
          )
          .fold<int>(0, (int s, GradingRecord r) => s + r.quantity);
      final int dirtyGraded = gradingRecords
          .where(
            (GradingRecord r) =>
                r.date == iso &&
                (r.quality.toLowerCase().contains('dirty') ||
                    r.quality.toLowerCase().contains('soil')),
          )
          .fold<int>(0, (int s, GradingRecord r) => s + r.quantity);
      final int cleanGraded = gradingRecords
          .where(
            (GradingRecord r) =>
                r.date == iso &&
                (r.quality.toLowerCase().contains('good') ||
                    r.quality.toLowerCase().contains('clean') ||
                    r.quality.toLowerCase().contains('sellable')),
          )
          .fold<int>(0, (int s, GradingRecord r) => s + r.quantity);
      final bool isToday = iso == _isoDate(today);
      final int liveInspected =
          liveGoodEggs + liveCrackedEggs + liveDirtyEggs;
      final int dayClean =
          cleanGraded > 0 ? cleanGraded : (isToday ? liveGoodEggs : 0);
      final int dayCracked = crackedGraded > 0
          ? crackedGraded
          : (isToday ? liveCrackedEggs : 0);
      final int dayDirty =
          dirtyGraded > 0 ? dirtyGraded : (isToday ? liveDirtyEggs : 0);
      final int dayTotal = dayClean + dayCracked + dayDirty;
      points.add(
        ReportTrendPoint(
          label: '${cursor.month}/${cursor.day}',
          title: _reportDayTitle(cursor),
          production: produced > 0
              ? produced
              : (isToday ? liveInspected : dayTotal),
          sales: sold,
          losses: dayCracked + dayDirty,
          graded: graded > 0
              ? graded
              : (isToday ? liveInspected : dayTotal),
          collected: produced > 0
              ? produced
              : (isToday ? workerTodayCollection : 0),
          clean: dayClean,
          cracked: dayCracked,
          dirty: dayDirty,
        ),
      );
      cursor = cursor.add(const Duration(days: 1));
    }
    return points;
  }

  List<ReportTrendPoint> get reportTrendPoints {
    final DateTime now = DateTime.now();
    final DateTime today = DateTime(now.year, now.month, now.day);
    return reportTrendPointsForRange(
      today.subtract(const Duration(days: 6)),
      today,
    );
  }

  static String _reportDayTitle(DateTime day) {
    const List<String> weekdays = <String>[
      'Monday',
      'Tuesday',
      'Wednesday',
      'Thursday',
      'Friday',
      'Saturday',
      'Sunday',
    ];
    const List<String> months = <String>[
      'Jan',
      'Feb',
      'Mar',
      'Apr',
      'May',
      'Jun',
      'Jul',
      'Aug',
      'Sep',
      'Oct',
      'Nov',
      'Dec',
    ];
    return '${weekdays[day.weekday - 1]} · ${months[day.month - 1]} ${day.day}';
  }

  List<ReportBreakdownRow> reportBreakdownFor(
    List<ReportTrendPoint> points,
  ) {
    return points
        .map(
          (ReportTrendPoint p) => ReportBreakdownRow(
            label: p.label,
            title: p.title.isEmpty ? p.label : p.title,
            good: p.clean,
            dirty: p.dirty,
            cracked: p.cracked,
          ),
        )
        .toList();
  }

  List<ReportBreakdownRow> get reportWeeklyBreakdown {
    return reportBreakdownFor(reportTrendPoints);
  }

  int get todayProductionTotal {
    final String today = _isoDate(DateTime.now());
    return productionRecords
        .where((ProductionRecord record) => record.date == today)
        .fold<int>(0, (int sum, ProductionRecord record) => sum + record.count);
  }

  int get totalInventoryUnits =>
      inventoryItems.fold<int>(0, (int total, item) => total + item.quantity);

  int get lowStockCount => inventoryItems
      .where((item) => item.minThreshold > 0 && item.quantity <= item.minThreshold)
      .length;

  /// Sellable egg sizes shown to sellers. 1 tray = [eggsPerTray] eggs.
  static const List<String> sellableEggSizes = <String>[
    'Small',
    'Medium',
    'Large',
    'Jumbo',
  ];
  static const int eggsPerTray = 30;

  /// Maps any size string onto the four system sizes only.
  /// Peewee / Extra Large are not classes — aliases → Small / Jumbo.
  static String normalizeSellableSize(String raw) {
    final String key = raw.trim().toLowerCase();
    switch (key) {
      case 'small':
      case 's':
      case 'peewee': // not a system size
      case 'pw':
        return 'Small';
      case 'medium':
      case 'm':
      case 'med':
        return 'Medium';
      case 'large':
      case 'l':
        return 'Large';
      case 'jumbo':
      case 'j':
      case 'extra large': // not a system size
      case 'extra-large':
      case 'extralarge':
      case 'xl':
      case 'x-large':
        return 'Jumbo';
      default:
        return raw.trim().isEmpty ? 'Medium' : raw.trim();
    }
  }

  bool _isGoodSellableLabel(String label, String category) {
    final String low = '$label $category'.toLowerCase();
    if (low.contains('crack') ||
        low.contains('dirty') ||
        low.contains('soil') ||
        low.contains('stain') ||
        low.contains('reject') ||
        low.contains('empty')) {
      return false;
    }
    return low.contains('good') ||
        low.contains('clean') ||
        low.contains('no crack') ||
        category.toLowerCase().contains('goodeggs') ||
        // Weighed clean eggs sometimes arrive with a plain "Egg" label.
        (low.contains('egg') && !low.contains('crack') && !low.contains('dirty'));
  }

  /// Live SmartSort Good eggs that already have a size (from camera board + IoT).
  Map<String, int> liveGoodEggsBySize() {
    final Map<String, int> fromBoard = <String, int>{
      for (final String size in sellableEggSizes) size: 0,
    };
    for (final DetectionRecord row in detectionRecords) {
      if (!row.hasSellableSize) {
        continue;
      }
      if (!_isGoodSellableLabel(row.label, row.category)) {
        continue;
      }
      final String rawSize = row.sizeClassRaw.trim().isNotEmpty &&
              row.sizeClassRaw.toLowerCase() != 'pending' &&
              row.sizeClassRaw.toLowerCase() != 'n/a'
          ? row.sizeClassRaw
          : row.sizeClass.label;
      final String key = normalizeSellableSize(rawSize);
      if (!fromBoard.containsKey(key)) {
        continue;
      }
      fromBoard[key] = (fromBoard[key] ?? 0) + 1;
    }

    final Map<String, int> fromIot = <String, int>{
      for (final String size in sellableEggSizes) size: 0,
    };
    for (final IotEggReading row in iotReadings) {
      if (row.displayGrade != 'Good') {
        continue;
      }
      String rawSize = row.sizeClass.trim();
      if (rawSize.isEmpty || rawSize.toLowerCase() == 'pending') {
        if (row.weightGrams < 5.0) {
          continue;
        }
        rawSize = EggSizeClass.fromGrams(row.weightGrams).label;
      }
      final String key = normalizeSellableSize(rawSize);
      if (!fromIot.containsKey(key)) {
        continue;
      }
      fromIot[key] = (fromIot[key] ?? 0) + 1;
    }

    return <String, int>{
      for (final String size in sellableEggSizes)
        size: <int>[
          fromBoard[size] ?? 0,
          fromIot[size] ?? 0,
          _farmSizedGood[size] ?? 0,
        ].reduce((int a, int b) => a > b ? a : b),
    };
  }

  /// Keep grading / inventory / sales on one shared IoT ledger.
  /// Live sized Good eggs → `auto-stock-*`; cracked/dirty → `auto-waste-*`.
  void reconcileLinkedEggStock({bool persist = false}) {
    final Map<String, int> live = liveGoodEggsBySize();
    final List<GradingRecord> manual = gradingRecords
        .where((GradingRecord r) => !r.id.startsWith('auto-'))
        .toList();
    final Map<String, int> manualGood = <String, int>{
      for (final String size in sellableEggSizes) size: 0,
    };
    int manualCracked = 0;
    int manualDirty = 0;
    for (final GradingRecord record in manual) {
      final String q = record.quality.trim().toLowerCase();
      if (q == 'good' || q.contains('clean')) {
        final String key = normalizeSellableSize(record.size);
        if (!manualGood.containsKey(key)) {
          continue;
        }
        manualGood[key] = (manualGood[key] ?? 0) + record.quantity;
      } else if (q.contains('crack')) {
        manualCracked += record.quantity;
      } else if (q.contains('dirt') ||
          q.contains('soil') ||
          q.contains('reject') ||
          q.contains('waste')) {
        manualDirty += record.quantity;
      }
    }

    final String today = _isoDate(DateTime.now());
    final List<GradingRecord> autos = <GradingRecord>[];
    for (final String size in sellableEggSizes) {
      final int liveQty = live[size] ?? 0;
      final int manualQty = manualGood[size] ?? 0;
      final int autoQty = liveQty > manualQty ? liveQty - manualQty : 0;
      if (autoQty <= 0) {
        continue;
      }
      autos.add(
        GradingRecord(
          id: 'auto-stock-$size',
          date: today,
          time: 'Live',
          batchId: 'SMARTSORT',
          size: size,
          quality: 'Good',
          quantity: autoQty,
          gradedBy: 'SmartSort',
        ),
      );
    }

    // Sized cracked/dirty from camera board (quality + size when weighed).
    final List<GradingRecord> sizedWaste =
        _autoSizedWasteFromDetections(today);
    autos.addAll(sizedWaste);

    // If waste has no size yet, keep day totals so Reports / QC still move.
    final int sizedCrack = sizedWaste
        .where((GradingRecord r) => r.quality == 'Cracked')
        .fold<int>(0, (int s, GradingRecord r) => s + r.quantity);
    final int sizedDirty = sizedWaste
        .where((GradingRecord r) => r.quality == 'Dirty')
        .fold<int>(0, (int s, GradingRecord r) => s + r.quantity);
    final int crackNeed = liveCrackedEggs - manualCracked - sizedCrack;
    if (crackNeed > 0) {
      autos.add(
        GradingRecord(
          id: 'auto-waste-cracked',
          date: today,
          time: 'Live',
          batchId: 'SMARTSORT',
          size: 'Large',
          quality: 'Cracked',
          quantity: crackNeed,
          gradedBy: 'SmartSort',
        ),
      );
    }
    final int dirtyNeed = liveDirtyEggs - manualDirty - sizedDirty;
    if (dirtyNeed > 0) {
      autos.add(
        GradingRecord(
          id: 'auto-waste-dirty',
          date: today,
          time: 'Live',
          batchId: 'SMARTSORT',
          size: 'Large',
          quality: 'Dirty',
          quantity: dirtyNeed,
          gradedBy: 'SmartSort',
        ),
      );
    }

    gradingRecords = <GradingRecord>[...autos, ...manual];
    _syncTrayInventoryFromGrading();
    if (persist) {
      unawaited(persistFarm());
    }
  }

  List<GradingRecord> _autoSizedWasteFromDetections(String today) {
    final Map<String, int> crackedBySize = <String, int>{
      for (final String size in sellableEggSizes) size: 0,
    };
    final Map<String, int> dirtyBySize = <String, int>{
      for (final String size in sellableEggSizes) size: 0,
    };
    for (final DetectionRecord row in detectionRecords) {
      final DateTime? parsed = DateTime.tryParse(row.timestamp)?.toLocal();
      if (parsed == null || _isoDate(parsed) != today) {
        continue;
      }
      if (row.isPendingWeight || row.weightGrams < 5.0) {
        continue;
      }
      final String low = '${row.label} ${row.category}'.toLowerCase();
      final String rawSize = row.sizeClassRaw.trim().isNotEmpty &&
              row.sizeClassRaw.toLowerCase() != 'pending'
          ? row.sizeClassRaw
          : row.sizeClass.label;
      final String key = normalizeSellableSize(rawSize);
      if (!sellableEggSizes.contains(key)) {
        continue;
      }
      if (low.contains('crack')) {
        crackedBySize[key] = (crackedBySize[key] ?? 0) + 1;
      } else if (low.contains('dirty') ||
          low.contains('soil') ||
          low.contains('stain')) {
        dirtyBySize[key] = (dirtyBySize[key] ?? 0) + 1;
      }
    }

    final List<GradingRecord> rows = <GradingRecord>[];
    for (final String size in sellableEggSizes) {
      final int crack = crackedBySize[size] ?? 0;
      if (crack > 0) {
        rows.add(
          GradingRecord(
            id: 'auto-waste-cracked-$size',
            date: today,
            time: 'Live',
            batchId: 'SMARTSORT',
            size: size,
            quality: 'Cracked',
            quantity: crack,
            gradedBy: 'SmartSort',
          ),
        );
      }
      final int dirty = dirtyBySize[size] ?? 0;
      if (dirty > 0) {
        rows.add(
          GradingRecord(
            id: 'auto-waste-dirty-$size',
            date: today,
            time: 'Live',
            batchId: 'SMARTSORT',
            size: size,
            quality: 'Dirty',
            quantity: dirty,
            gradedBy: 'SmartSort',
          ),
        );
      }
    }
    return rows;
  }

  int eggsAvailableForSize(String size) {
    final String key = normalizeSellableSize(size);
    // Shared ledger: manual grading + auto-stock from live SmartSort.
    final int graded = gradingRecords
        .where(
          (GradingRecord record) =>
              record.quality.trim().toLowerCase() == 'good' &&
              normalizeSellableSize(record.size) == key,
        )
        .fold<int>(
          0,
          (int sum, GradingRecord record) => sum + record.quantity,
        );
    final int live = liveGoodEggsBySize()[key] ?? 0;
    // Prefer the higher supply so live IoT and grading stay connected.
    final int supply = graded > live ? graded : live;
    final int sold = eggSales
        .where(
          (EggSale sale) => normalizeSellableSize(sale.size) == key,
        )
        .fold<int>(0, (int sum, EggSale sale) => sum + sale.eggCount);
    final int left = supply - sold;
    return left < 0 ? 0 : left;
  }

  int traysAvailableForSize(String size) =>
      eggsAvailableForSize(size) ~/ eggsPerTray;

  Map<String, int> get sellableEggsBySize => <String, int>{
        for (final String size in sellableEggSizes)
          size: eggsAvailableForSize(size),
      };

  Map<String, int> get availableTraysBySize => <String, int>{
        for (final String size in sellableEggSizes)
          size: traysAvailableForSize(size),
      };

  /// Full trays ready for sale across Small / Medium / Large / Jumbo.
  int get availableTrays => sellableEggSizes.fold<int>(
        0,
        (int sum, String size) => sum + traysAvailableForSize(size),
      );

  int get availableSellableEggs => sellableEggSizes.fold<int>(
        0,
        (int sum, String size) => sum + eggsAvailableForSize(size),
      );

  bool get hasTodayTrayStock => availableTrays > 0;

  InventoryItem _withQuantity(InventoryItem item, int quantity) {
    return InventoryItem(
      id: item.id,
      name: item.name,
      sku: item.sku,
      category: item.category,
      zoneId: item.zoneId,
      quantity: quantity.clamp(0, item.maxCapacity),
      minThreshold: item.minThreshold,
      maxCapacity: item.maxCapacity,
      unit: item.unit,
    );
  }

  /// Admin sets how many trays are available to sell today (1 tray = 30 eggs).
  void setTodayTrayStock(int trays) {
    final int safeTrays = trays < 0 ? 0 : trays;
    final int eggs = safeTrays * 30;
    final String stamp = DateTime.now().toUtc().toIso8601String();
    final String day = _isoDate(DateTime.now());
    final List<InventoryMovement> moves = <InventoryMovement>[];
    final List<InventoryItem> next = <InventoryItem>[];

    for (final InventoryItem item in inventoryItems) {
      if (item.id == 'inv-trays') {
        next.add(_withQuantity(item, safeTrays));
        moves.add(
          InventoryMovement(
            id: 'mov-today-trays-$stamp',
            itemId: item.id,
            movementType: 'stock_in',
            source: 'Admin today trays',
            quantityDelta: safeTrays - item.quantity,
            quantityAfter: safeTrays.clamp(0, item.maxCapacity),
            timestamp: stamp,
            note: 'Set $safeTrays tray(s) available for $day',
          ),
        );
        continue;
      }
      if (item.id == 'inv-egg-a') {
        next.add(_withQuantity(item, eggs));
        moves.add(
          InventoryMovement(
            id: 'mov-today-eggs-$stamp',
            itemId: item.id,
            movementType: 'stock_in',
            source: 'Admin today trays',
            quantityDelta: eggs - item.quantity,
            quantityAfter: eggs.clamp(0, item.maxCapacity),
            timestamp: stamp,
            note: '$safeTrays tray(s) × 30 = $eggs Grade A eggs for $day',
          ),
        );
        continue;
      }
      next.add(item);
    }

    inventoryItems = next;
    inventoryMovements = <InventoryMovement>[...moves, ...inventoryMovements]
        .take(500)
        .toList();
    todayTrayStockDate = day;
    todayTrayStockSet = safeTrays;
    unawaited(persistFarm());
    notifyListeners();
  }

  /// Hard-deletes today's tray allocation from UI + shared farm DB (stock → 0).
  void deleteTodayTrayStock() {
    final String stamp = DateTime.now().toUtc().toIso8601String();
    final String day = todayTrayStockDate.isNotEmpty
        ? todayTrayStockDate
        : _isoDate(DateTime.now());
    final List<InventoryMovement> moves = <InventoryMovement>[];
    final List<InventoryItem> next = <InventoryItem>[];

    for (final InventoryItem item in inventoryItems) {
      if (item.id == 'inv-trays' || item.id == 'inv-egg-a') {
        final int before = item.quantity;
        next.add(_withQuantity(item, 0));
        if (before != 0) {
          moves.add(
            InventoryMovement(
              id: 'mov-del-${item.id}-$stamp',
              itemId: item.id,
              movementType: 'stock_out',
              source: 'Admin delete trays',
              quantityDelta: -before,
              quantityAfter: 0,
              timestamp: stamp,
              note: 'Hard-deleted today tray stock for $day',
            ),
          );
        }
        continue;
      }
      next.add(item);
    }

    inventoryItems = next;
    if (moves.isNotEmpty) {
      inventoryMovements = <InventoryMovement>[...moves, ...inventoryMovements]
          .take(500)
          .toList();
    }
    todayTrayStockDate = '';
    todayTrayStockSet = 0;
    unawaited(persistFarm());
    notifyListeners();
  }

  static String _isoDate(DateTime date) {
    final String month = date.month.toString().padLeft(2, '0');
    final String day = date.day.toString().padLeft(2, '0');
    return '${date.year}-$month-$day';
  }

  Future<void> restoreLocalSession() async {
    try {
      await themeController.load();
    } catch (_) {}
    try {
      await _loadFarmFromDisk();
    } catch (_) {}
    try {
      String? token = await SecureSessionStore.read();
      if (token == null || token.isEmpty) {
        final SharedPreferences prefs = await SharedPreferences.getInstance();
        token = prefs.getString(_sessionStorageKey);
        if (token != null && token.isNotEmpty) {
          await SecureSessionStore.write(token);
          await prefs.remove(_sessionStorageKey);
        }
      }
      if (token == null || token.isEmpty) {
        return;
      }
      await _restoreOfflineSession(token, notify: false);
      // Always re-validate with /auth/me on hard refresh so last_seen updates
      // and a missing cached profile cannot leave the UI stuck on /auth.
      if (!_isLocalSessionToken(token)) {
        try {
          backendBaseUrl = ApiConfig.apiBaseUrl;
          _authApi = AuthApi(baseUrl: backendBaseUrl);
          final result = await _authApi.me(
            token,
            timeout: const Duration(seconds: 12),
          );
          _applySession(
            await _respectSalesDesk(DemoUser.fromJson(result.user)),
            result.session,
          );
          backendReachable = true;
          await _persistCachedUser();
        } on AuthException catch (error) {
          if (error.isUnauthorized) {
            await SecureSessionStore.clear();
            _clearSession(notify: false);
          }
        } catch (_) {
          // Keep offline-restored session if the farm is temporarily unreachable.
        }
      }
    } catch (_) {}
  }

  Future<void> _startEggSync() async {
    try {
      final EggRecordStore store = EggRecordStore();
      await store.open();
      _eggStore = store;
      _eggSync = EggSyncEngine(store, push: _pushEggRecord);
      await _refreshEggCounts();
      _eggSyncTimer?.cancel();
      _eggSyncTimer = Timer.periodic(
        const Duration(seconds: 8),
        (_) => unawaited(_syncEggs()),
      );
      unawaited(_syncEggs());
    } catch (_) {}
  }

  Future<void> _refreshEggCounts() async {
    final EggRecordStore? store = _eggStore;
    if (store == null) {
      return;
    }
    final counts = await store.counts();
    if (counts.pending == eggPendingCount && counts.synced == eggSyncedCount) {
      return;
    }
    eggPendingCount = counts.pending;
    eggSyncedCount = counts.synced;
    notifyListeners();
  }

  Future<EggPushResult> _pushEggRecord(EggRecord record) async {
    final String? token = _sessionToken;
    if (token == null || _isLocalSessionToken(token)) {
      return EggPushResult.failed;
    }
    final http.Response response = await http
        .post(
          Uri.parse('$backendBaseUrl/api/egg-records'),
          headers: <String, String>{
            ..._authHeaders,
            'Content-Type': 'application/json',
          },
          body: jsonEncode(record.toJson()),
        )
        .timeout(const Duration(seconds: 8));
    if (response.statusCode != 200) {
      return EggPushResult.failed;
    }
    final Object? parsed = jsonDecode(response.body);
    if (parsed is Map && parsed['syncStatus'] == 'synced') {
      return EggPushResult.synced;
    }
    // Farm SQLite accepted the row; cloud upload may still be pending.
    if (parsed is Map && parsed['ok'] == true) {
      final Object? status = parsed['syncStatus'];
      if (status == 'pending' || status == 'local') {
        return EggPushResult.synced;
      }
      return EggPushResult.pending;
    }
    return EggPushResult.failed;
  }

  Future<void> _syncEggs() async {
    final EggSyncEngine? engine = _eggSync;
    if (engine == null) {
      return;
    }
    final String? token = _sessionToken;
    engine.serverReachable = backendReachable &&
        token != null &&
        !_isLocalSessionToken(token);
    try {
      await engine.syncOnce();
    } catch (_) {}
    await _refreshEggCounts();
  }

  String _stableEggId(Map<String, dynamic> row) {
    final String given = (row['id'] as String?)?.trim() ?? '';
    if (RegExp(r'^[A-Za-z0-9_-]{8,80}$').hasMatch(given)) {
      return given;
    }
    final String raw =
        '${row['timestamp']}|${row['weightGrams']}|${row['label']}|${row['category']}';
    var hash = 2166136261;
    for (final int byte in utf8.encode(raw)) {
      hash ^= byte;
      hash = (hash * 16777619) & 0xFFFFFFFF;
    }
    return 'egg${hash.toRadixString(16)}';
  }

  Future<void> _rememberDetections(List<dynamic> raw) async {
    final EggRecordStore? store = _eggStore;
    if (store == null) {
      return;
    }
    final DateTime due = DateTime.now().toUtc();
    for (final dynamic item in raw) {
      if (item is! Map) {
        continue;
      }
      final Map<String, dynamic> row = Map<String, dynamic>.from(item);
      final double weight = (row['weightGrams'] as num?)?.toDouble() ?? 0;
      if (weight <= 0 || weight >= 500) {
        continue;
      }
      final String category = row['category'] as String? ?? '';
      final String sorting = category == 'goodEggs'
          ? 'Good'
          : category == 'crackedEggs'
              ? 'Cracked'
              : category == 'dirtyEggs'
                  ? 'Dirty'
                  : 'UNSORTED';
      final String size = (row['sizeClass'] as String?)?.trim().isNotEmpty == true
          ? row['sizeClass'] as String
          : EggSizeClass.fromGrams(weight).name;
      final DateTime created =
          DateTime.tryParse(row['timestamp'] as String? ?? '')?.toUtc() ?? due;
      await store.insertIgnore(
        EggRecord(
          id: _stableEggId(row),
          createdAt: created,
          weight: weight,
          size: size,
          cameraResult: (row['label'] as String?) ?? '',
          sortingResult: sorting,
          syncStatus: 'pending',
          attempts: 0,
          nextAttemptAt: due,
        ),
      );
    }
    await _syncEggs();
  }

  Future<void> startBackgroundServices() async {
    await connectBackend(silent: true);
    ensureDailyProductionRollover();
    workerTodayCollection = todayProductionTotal > workerTodayCollection
        ? todayProductionTotal
        : workerTodayCollection;
    await _loadNotificationReadState();
    refreshOperationalNotifications();
    _startConnectivityWatch();
    await _startEggSync();
    startLiveInspectionPolling();
    // Do not mass-delete egg_readings from the client (IDOR / data wipe).
    startIotReadingsListener();
    final String? token = _sessionToken;
    if (token != null && !_isLocalSessionToken(token)) {
      unawaited(_refreshSessionFromServer(token));
    }
  }

  Future<bool> connectBackend({bool silent = false}) async {
    // Hosted web → Worker same-origin (proxies to FARM_ORIGIN). Never ping
    // egg-farm.eggsorting.site — that DNS is often parked and breaks Live Camera.
    if (ApiConfig.isHostedHttpsWeb) {
      final String api = ApiConfig.apiBaseUrl;
      backendBaseUrl = api;
      _authApi = AuthApi(baseUrl: api);
      // Don't stall buttons on a fresh ping when we already know the farm is up.
      if (backendReachable) {
        unawaited(
          OfflineStore.ping(api).then((bool ok) {
            backendReachable = ok;
          }),
        );
        return true;
      }
      final bool ok = await OfflineStore.ping(api);
      backendReachable = ok;
      if (!ok && !silent) {
        throw AuthException(
          'Farm Cloudflare API offline. On the farm PC run start-egg-backend.bat then start-egg-tunnel.bat.',
          code: 'backend_unreachable',
        );
      }
      return ok;
    }
    final String? found = await ApiConfig.discover(preferred: backendBaseUrl);
    if (found == null) {
      backendReachable = false;
      if (!silent) {
        throw AuthException(
          'Cannot reach the farm over Cloudflare. On the farm PC run start-egg-farm.bat (backend + tunnel).',
          code: 'backend_unreachable',
        );
      }
      return false;
    }
    if (found != backendBaseUrl) {
      backendBaseUrl = found;
      _authApi = AuthApi(baseUrl: found);
    }
    backendReachable = true;
    return true;
  }

  /// Farm login is separate from Firebase Auth. Ensure a Firebase session so
  /// egg_readings listeners work when older rules still require request.auth.
  Future<void> _ensureFirebaseAuthForFirestore() async {
    if (Firebase.apps.isEmpty) {
      return;
    }
    if (firebase_auth.FirebaseAuth.instance.currentUser != null) {
      return;
    }
    try {
      await firebase_auth.FirebaseAuth.instance.signInAnonymously();
    } catch (_) {
      // Anonymous Auth may be disabled — deployed rules allow public egg read.
    }
  }

  Future<void> _mirrorFirebaseEmailAuth({
    required String email,
    required String password,
  }) async {
    if (Firebase.apps.isEmpty || password.isEmpty || password == 'google') {
      return;
    }
    try {
      await firebase_auth.FirebaseAuth.instance
          .signInWithEmailAndPassword(
            email: email.trim(),
            password: password,
          )
          .timeout(const Duration(seconds: 4));
    } catch (_) {
      try {
        await firebase_auth.FirebaseAuth.instance
            .createUserWithEmailAndPassword(
              email: email.trim(),
              password: password,
            )
            .timeout(const Duration(seconds: 4));
      } catch (_) {
        try {
          await _ensureFirebaseAuthForFirestore()
              .timeout(const Duration(seconds: 3));
        } catch (_) {}
      }
    }
  }

  /// Firebase + farm pull must never block the login screen from opening home.
  Future<void> _finishLoginInBackground({
    required String email,
    required String password,
  }) async {
    try {
      await _mirrorFirebaseEmailAuth(email: email, password: password);
    } catch (_) {}
    try {
      await _pullRemoteFarmIfAny().timeout(const Duration(seconds: 8));
    } catch (_) {}
  }

  void startIotReadingsListener() {
    _iotSubscription?.cancel();
    if (Firebase.apps.isEmpty) {
      return;
    }
    unawaited(() async {
      await _ensureFirebaseAuthForFirestore();
      _attachEggReadingsListener();
    }());
  }

  void _attachEggReadingsListener() {
    _iotSubscription?.cancel();
    try {
      _iotSubscription = FirebaseFirestore.instance
          .collection('egg_readings')
          .orderBy('createdAt', descending: true)
          .limit(80)
          .snapshots()
          .listen(
            (QuerySnapshot<Map<String, dynamic>> snapshot) {
              final List<IotEggReading> next = snapshot.docs
                  .map(IotEggReading.fromDoc)
                  .toList()
                ..sort(
                  (IotEggReading a, IotEggReading b) =>
                      b.createdAt.compareTo(a.createdAt),
                );
              iotReadings = next;
              _applyTodaysCountsFromIot(next);
              reconcileLinkedEggStock(persist: true);
              // Never let a late snapshot reduce live farm counts.
              // Live SIZE CLASS comes from farm /metrics (current load cell).
              if (next.isNotEmpty) {
                liveInspectionConnected = true;
              }
              // Clear stale permission banner once snapshots succeed.
              if (liveInspectionStatus.toLowerCase().contains('firestore')) {
                liveInspectionStatus = 'Live inspection running';
              }
    notifyListeners();
            },
            onError: (Object error) {
              // Fallback without orderBy if index missing — still live updates.
              _iotSubscription?.cancel();
              _iotSubscription = FirebaseFirestore.instance
                  .collection('egg_readings')
                  .limit(80)
                  .snapshots()
                  .listen(
                    (QuerySnapshot<Map<String, dynamic>> snapshot) {
                      final List<IotEggReading> next = snapshot.docs
                          .map(IotEggReading.fromDoc)
                          .toList()
                        ..sort(
                          (IotEggReading a, IotEggReading b) =>
                              b.createdAt.compareTo(a.createdAt),
                        );
                      iotReadings = next;
                      _applyTodaysCountsFromIot(next);
                      reconcileLinkedEggStock(persist: true);
                      if (next.isNotEmpty) {
                        liveInspectionConnected = true;
                      }
                      if (liveInspectionStatus
                          .toLowerCase()
                          .contains('firestore')) {
                        liveInspectionStatus = 'Live inspection running';
                      }
                      notifyListeners();
                    },
                    onError: (Object err2) {
                      // Farm /metrics + /records still drive Live Inspection.
                      if (detectionRecords.isEmpty && !liveAwaitingWeight) {
                        liveInspectionStatus =
                            'Firestore IoT error: $err2';
                      }
              notifyListeners();
                    },
                  );
            },
          );
    } catch (_) {}
  }

  Future<void> restoreSession() => restoreLocalSession();

  Future<void> _refreshSessionFromServer(String token) async {
    if (_isLocalSessionToken(token)) {
      return;
    }
    try {
      final result = await _authApi.me(
        token,
        timeout: const Duration(seconds: 12),
      );
      _applySession(
        await _respectSalesDesk(DemoUser.fromJson(result.user)),
        result.session,
      );
      backendReachable = true;
      await _persistCachedUser();
      await _pullRemoteFarmIfAny();
      await _pushFarmIfDirty();
    } on AuthException catch (error) {
      if (error.isUnauthorized) {
        final SharedPreferences prefs = await SharedPreferences.getInstance();
        await prefs.remove(_sessionStorageKey);
        await SecureSessionStore.clear();
        await OfflineStore.clearCachedUser();
        _clearSession(notify: true);
        onUnauthenticated?.call();
      }
    } catch (_) {}
  }

  Future<void> _restoreOfflineSession(
    String token, {
    bool notify = true,
  }) async {
    // Reject legacy local-only tokens — sessions must come from Firebase auth.
    if (_isLocalSessionToken(token)) {
      await SecureSessionStore.clear();
      await OfflineStore.clearCachedUser();
      await OfflineStore.clearLocalAccounts();
      return;
    }
    final cached = await OfflineStore.loadCachedUser();
    if (cached == null) {
      return;
    }
    _currentUser = DemoUser.fromJson(cached.user);
    _sessionToken = token;
    _sessionExpiresAt = cached.expiresAt.isAfter(DateTime.now().toUtc())
        ? cached.expiresAt
        : DateTime.now().toUtc().add(const Duration(hours: 12));
    _armSessionTimers(_sessionExpiresAt!);
    backendReachable = false;
    if (notify) {
      notifyListeners();
    }
  }

  void _startConnectivityWatch() {
    _connectivityTimer?.cancel();
    unawaited(_refreshConnectivity());
    _connectivityTimer = Timer.periodic(
      const Duration(seconds: 12),
      (_) => unawaited(_refreshConnectivity()),
    );
  }

  Future<void> _refreshConnectivity() async {
    final bool online = await OfflineStore.ping(liveInspectionBackendUrl);
    final bool changed = online != backendReachable;
    backendReachable = online;
    if (online) {
      await _pushFarmIfDirty();
      unawaited(_syncEggs());
      if (_sessionToken != null) {
        try {
          final result = await _authApi.me(_sessionToken!);
          _currentUser = await _respectSalesDesk(DemoUser.fromJson(result.user));
          _sessionExpiresAt = result.session.expiresAt;
          await _persistCachedUser();
        } catch (_) {}
      }
    }
    if (changed) {
      refreshOperationalNotifications();
    }
  }

  Future<void> _loadFarmFromDisk() async {
    // Hydrate sales/inventory immediately so a refresh does not wipe history
    // while the remote /farm/snapshot pull is still in flight.
    try {
      final Map<String, dynamic>? stored = await OfflineStore.loadFarm();
      if (stored != null && stored.isNotEmpty) {
        _applyFarmSnapshot(stored);
      }
    } catch (_) {}
    farmSyncPending = await OfflineStore.isDirty();
  }

  Map<String, dynamic> _farmSnapshot() {
    return <String, dynamic>{
      'updatedAt': DateTime.now().toUtc().toIso8601String(),
      'production': productionRecords.map((ProductionRecord r) => r.toJson()).toList(),
      'grading': gradingRecords.map((GradingRecord r) => r.toJson()).toList(),
      'inventory': inventoryItems.map((InventoryItem r) => r.toJson()).toList(),
      'zones': inventoryZones.map((InventoryZone r) => r.toJson()).toList(),
      'movements':
          inventoryMovements.map((InventoryMovement r) => r.toJson()).toList(),
      'devices': inventoryDevices.map((InventoryDevice r) => r.toJson()).toList(),
      'workerTodayCollection': workerTodayCollection,
      'eggSales': eggSales.map((EggSale sale) => sale.toJson()).toList(),
      'deletedEggSaleIds': deletedEggSaleIds.toList(),
      'todayTrayStockDate': todayTrayStockDate,
      'todayTrayStockSet': todayTrayStockSet,
      'liveGoodEggs': liveGoodEggs,
      'liveCrackedEggs': liveCrackedEggs,
      'liveDirtyEggs': liveDirtyEggs,
      'liveCountersDate': liveCountersDate,
      'detectionRecords':
          detectionRecords.map((DetectionRecord r) => r.toJson()).toList(),
    };
  }

  void _applyFarmSnapshot(Map<String, dynamic> stored) {
    final List<dynamic> production = stored['production'] as List<dynamic>? ?? <dynamic>[];
    if (production.isNotEmpty) {
      productionRecords = production
          .whereType<Map<String, dynamic>>()
          .map(ProductionRecord.fromJson)
          .toList();
    }
    final List<dynamic> grading = stored['grading'] as List<dynamic>? ?? <dynamic>[];
    if (grading.isNotEmpty) {
      gradingRecords = grading
          .whereType<Map<String, dynamic>>()
          .map(GradingRecord.fromJson)
          .toList();
    }
    final List<dynamic> inventory = stored['inventory'] as List<dynamic>? ?? <dynamic>[];
    if (inventory.isNotEmpty) {
      inventoryItems = inventory
          .whereType<Map<String, dynamic>>()
          .map(InventoryItem.fromJson)
          .toList();
    }
    final List<dynamic> zones = stored['zones'] as List<dynamic>? ?? <dynamic>[];
    if (zones.isNotEmpty) {
      inventoryZones = zones
          .whereType<Map<String, dynamic>>()
          .map(InventoryZone.fromJson)
          .toList();
    }
    final List<dynamic> movements = stored['movements'] as List<dynamic>? ?? <dynamic>[];
    if (movements.isNotEmpty) {
      inventoryMovements = movements
          .whereType<Map<String, dynamic>>()
          .map(InventoryMovement.fromJson)
          .toList();
    }
    final List<dynamic> devices = stored['devices'] as List<dynamic>? ?? <dynamic>[];
    if (devices.isNotEmpty) {
      inventoryDevices = devices
          .whereType<Map<String, dynamic>>()
          .map(InventoryDevice.fromJson)
          .toList();
    }
    workerTodayCollection =
        stored['workerTodayCollection'] as int? ?? workerTodayCollection;
    if (stored.containsKey('deletedEggSaleIds')) {
      final Object? rawDeleted = stored['deletedEggSaleIds'];
      if (rawDeleted is List) {
        deletedEggSaleIds = <String>{
          ...deletedEggSaleIds,
          ...rawDeleted
              .map((Object? e) => e.toString())
              .where((String e) => e.isNotEmpty),
        };
      }
    }
    if (stored.containsKey('eggSales')) {
      final List<dynamic> sales = stored['eggSales'] as List<dynamic>? ?? <dynamic>[];
      final List<EggSale> remoteSales = sales
          .whereType<Map>()
          .map((Map<dynamic, dynamic> item) =>
              EggSale.fromJson(Map<String, dynamic>.from(item)))
          .toList();
      // Never drop local sales when a seller/admin snapshot arrives.
      eggSales = _mergeEggSales(eggSales, remoteSales);
    } else if (deletedEggSaleIds.isNotEmpty) {
      eggSales = eggSales
          .where((EggSale sale) => !deletedEggSaleIds.contains(sale.id))
          .toList();
    }
    if (stored.containsKey('todayTrayStockDate')) {
      todayTrayStockDate = stored['todayTrayStockDate'] as String? ?? '';
    }
    if (stored.containsKey('todayTrayStockSet')) {
      todayTrayStockSet = stored['todayTrayStockSet'] as int? ?? 0;
    }
    liveGoodEggs = stored['liveGoodEggs'] as int? ?? liveGoodEggs;
    liveCrackedEggs = stored['liveCrackedEggs'] as int? ?? liveCrackedEggs;
    liveDirtyEggs = stored['liveDirtyEggs'] as int? ?? liveDirtyEggs;
    liveCountersDate =
        stored['liveCountersDate'] as String? ?? liveCountersDate;
    ensureDailyProductionRollover(persist: false);
    if (workerTodayCollection <= 0) {
      workerTodayCollection = todayProductionTotal;
    }
    final List<dynamic> detections =
        stored['detectionRecords'] as List<dynamic>? ?? <dynamic>[];
    if (_liveBoardHardReset) {
      // Keep the admin Reset empty board; do not revive rows from farm cache.
      detectionRecords = const <DetectionRecord>[];
      liveGoodEggs = 0;
      liveCrackedEggs = 0;
      liveDirtyEggs = 0;
    } else if (detections.isNotEmpty) {
      final List<DetectionRecord> fromSnap = detections
          .whereType<Map>()
          .map(
            (Map<dynamic, dynamic> row) => DetectionRecord.fromJson(
              Map<String, dynamic>.from(row),
            ),
          )
          .toList();
      detectionRecords = _mergeDetectionRecords(detectionRecords, fromSnap);
      // Cached board rows still count even if /metrics was reset on farm restart.
      final ({int good, int cracked, int dirty}) boardCounts =
          _countsFromDetectionRecords();
      if (boardCounts.good > liveGoodEggs) {
        liveGoodEggs = boardCounts.good;
      }
      if (boardCounts.cracked > liveCrackedEggs) {
        liveCrackedEggs = boardCounts.cracked;
      }
      if (boardCounts.dirty > liveDirtyEggs) {
        liveDirtyEggs = boardCounts.dirty;
      }
    }
    reconcileLinkedEggStock();
  }

  Future<void> persistFarm({
    bool markDirty = true,
    bool notify = true,
    bool clearLiveBoard = false,
  }) async {
    if (clearLiveBoard || _liveBoardHardReset) {
      await OfflineStore.clearLiveDetections();
    }
    // Always write local ledger first so sales survive refresh / offline.
    try {
      await OfflineStore.saveFarm(
        _farmSnapshot(),
        allowEmptyLiveBoard: clearLiveBoard || _liveBoardHardReset,
      );
    } catch (_) {}
    if (!markDirty) {
      farmSyncPending = false;
      await OfflineStore.markSynced();
    } else {
      farmSyncPending = true;
      await OfflineStore.markDirty();
      if (backendReachable) {
        unawaited(_pushFarmIfDirty());
      }
    }
    if (notify) {
      notifyListeners();
    }
  }

  void replaceProductionRecords(List<ProductionRecord> records) {
    productionRecords = List<ProductionRecord>.from(records);
    workerTodayCollection = todayProductionTotal;
    refreshOperationalNotifications();
    unawaited(persistFarm());
  }

  String? _sellableInventoryIdForSale(EggSale sale) {
    final String size = sale.size.trim().toLowerCase();
    for (final InventoryItem item in inventoryItems) {
      if (item.category != 'Sellable Eggs') {
        continue;
      }
      final String hay =
          '${item.name} ${item.sku} ${item.id}'.toLowerCase();
      if (size.isNotEmpty && hay.contains(size)) {
        return item.id;
      }
    }
    for (final InventoryItem item in inventoryItems) {
      if (item.id == 'inv-egg-a' || item.category == 'Sellable Eggs') {
        return item.id;
      }
    }
    return null;
  }

  void _applySaleToInventory(EggSale sale, {bool reverse = false}) {
    final int eggsOut = sale.eggCount;
    if (eggsOut <= 0) {
      return;
    }
    final int eggDelta = reverse ? eggsOut : -eggsOut;
    final String? itemId = _sellableInventoryIdForSale(sale);
    if (itemId == null) {
      return;
    }
    final List<InventoryItem> nextItems = <InventoryItem>[];
    int eggsAfter = 0;
    for (final InventoryItem item in inventoryItems) {
      if (item.id != itemId) {
        nextItems.add(item);
        continue;
      }
      eggsAfter = (item.quantity + eggDelta).clamp(0, item.maxCapacity);
      nextItems.add(_withQuantity(item, eggsAfter));
    }
    inventoryItems = nextItems;

    final String stamp = DateTime.now().toUtc().toIso8601String();
    final List<InventoryMovement> nextMoves = <InventoryMovement>[
      InventoryMovement(
        id: reverse ? 'mov-sale-del-${sale.id}' : 'mov-sale-${sale.id}',
        itemId: itemId,
        movementType: reverse ? 'stock_in' : 'stock_out',
        source: reverse ? 'Sale deleted' : 'Egg Sales',
        quantityDelta: eggDelta,
        quantityAfter: eggsAfter,
        timestamp: reverse ? stamp : sale.createdAt,
        note: reverse
            ? 'Restored after hard-deleting sale ${sale.id}'
            : '${sale.perTray ? '${sale.quantity} tray(s)' : '${sale.quantity} pc'} '
                '${sale.size} • ${sale.sellerName.isEmpty ? sale.sellerEmail : sale.sellerName}'
                '${sale.buyer.isEmpty ? '' : ' → ${sale.buyer}'}',
      ),
      ...inventoryMovements,
    ];

    if (sale.perTray && sale.quantity > 0) {
      final int trayDelta = reverse ? sale.quantity : -sale.quantity;
      final List<InventoryItem> withTrays = <InventoryItem>[];
      for (final InventoryItem item in inventoryItems) {
        if (item.id != 'inv-trays') {
          withTrays.add(item);
          continue;
        }
        final int traysAfter =
            (item.quantity + trayDelta).clamp(0, item.maxCapacity);
        withTrays.add(_withQuantity(item, traysAfter));
        nextMoves.insert(
          0,
          InventoryMovement(
            id: reverse ? 'mov-tray-del-${sale.id}' : 'mov-tray-${sale.id}',
            itemId: item.id,
            movementType: reverse ? 'stock_in' : 'stock_out',
            source: reverse ? 'Sale deleted' : 'Egg Sales',
            quantityDelta: trayDelta,
            quantityAfter: traysAfter,
            timestamp: reverse ? stamp : sale.createdAt,
            note: reverse
                ? 'Restored trays after deleting ${sale.id}'
                : 'Trays sold with ${sale.id}',
          ),
        );
      }
      inventoryItems = withTrays;
    }

    inventoryMovements = nextMoves.take(500).toList();
  }

  List<EggSale> _mergeEggSales(List<EggSale> a, List<EggSale> b) {
    final Map<String, EggSale> byId = <String, EggSale>{};
    for (final EggSale sale in <EggSale>[...a, ...b]) {
      if (sale.id.isEmpty || deletedEggSaleIds.contains(sale.id)) {
        continue;
      }
      byId.putIfAbsent(sale.id, () => sale);
    }
    final List<EggSale> merged = byId.values.toList()
      ..sort((EggSale x, EggSale y) => y.createdAt.compareTo(x.createdAt));
    return merged;
  }

  Future<bool> addEggSale(EggSale sale) async {
    if (deletedEggSaleIds.contains(sale.id) ||
        eggSales.any((EggSale existing) => existing.id == sale.id)) {
      return false;
    }
    final String size = normalizeSellableSize(sale.size);
    final int needEggs = sale.eggCount;
    if (needEggs > eggsAvailableForSize(size)) {
      return false;
    }
    if (sale.perTray && sale.quantity > traysAvailableForSize(size)) {
      return false;
    }
    eggSales = <EggSale>[
      EggSale(
        id: sale.id,
        createdAt: sale.createdAt,
        soldBy: sale.soldBy,
        size: size,
        quantity: sale.quantity,
        unitPrice: sale.unitPrice,
        buyer: sale.buyer,
        payment: sale.payment,
        sellerName: sale.sellerName,
        sellerEmail: sale.sellerEmail,
      ),
      ...eggSales,
    ];
    _applySaleToInventory(eggSales.first);
    _syncTrayInventoryFromGrading();
    // Await local persist so a quick refresh cannot drop the new sale.
    await persistFarm();
    return true;
  }

  /// Permanently removes a sale from UI + shared farm DB and restores stock.
  void deleteEggSale(String id) {
    final String saleId = id.trim();
    if (saleId.isEmpty) {
      return;
    }
    EggSale? found;
    for (final EggSale sale in eggSales) {
      if (sale.id == saleId) {
        found = sale;
        break;
      }
    }
    deletedEggSaleIds = <String>{...deletedEggSaleIds, saleId};
    if (found != null) {
      eggSales =
          eggSales.where((EggSale sale) => sale.id != saleId).toList();
      _applySaleToInventory(found, reverse: true);
      // Drop the original stock-out rows tied to this sale id.
      inventoryMovements = inventoryMovements
          .where(
            (InventoryMovement m) =>
                m.id != 'mov-sale-$saleId' && m.id != 'mov-tray-$saleId',
          )
          .toList();
    } else {
      eggSales =
          eggSales.where((EggSale sale) => sale.id != saleId).toList();
    }
    _syncTrayInventoryFromGrading();
    unawaited(persistFarm());
    notifyListeners();
  }

  void replaceGradingRecords(List<GradingRecord> records) {
    gradingRecords = List<GradingRecord>.from(records)
        .where((GradingRecord r) => !r.id.startsWith('auto-'))
        .toList();
    reconcileLinkedEggStock(persist: true);
    notifyListeners();
  }

  /// Keeps packaging / Grade A / waste inventory rows aligned with live IoT.
  void _syncTrayInventoryFromGrading() {
    final int eggs = availableSellableEggs;
    final int trays = availableTrays;
    final int cracked = liveCrackedEggs;
    final int dirty = liveDirtyEggs;
    final List<InventoryItem> next = <InventoryItem>[];
    for (final InventoryItem item in inventoryItems) {
      if (item.id == 'inv-trays') {
        next.add(_withQuantity(item, trays));
        continue;
      }
      if (item.id == 'inv-egg-a') {
        next.add(_withQuantity(item, eggs));
        continue;
      }
      if (item.id == 'inv-cracked') {
        next.add(_withQuantity(item, cracked));
        continue;
      }
      if (item.id == 'inv-reject') {
        next.add(_withQuantity(item, dirty));
        continue;
      }
      next.add(item);
    }
    inventoryItems = next;
  }

  void replaceInventoryState({
    required List<InventoryItem> items,
    required List<InventoryMovement> movements,
    required List<InventoryDevice> devices,
    List<InventoryZone>? zones,
  }) {
    inventoryItems = List<InventoryItem>.from(items);
    inventoryMovements = List<InventoryMovement>.from(movements);
    inventoryDevices = List<InventoryDevice>.from(devices);
    if (zones != null) {
      inventoryZones = List<InventoryZone>.from(zones);
    }
    unawaited(persistFarm());
  }

  Future<void> _pushFarmIfDirty() async {
    final String? token = _sessionToken;
    if (token == null || !backendReachable) {
      return;
    }
    final bool dirty = await OfflineStore.isDirty();
    if (!dirty && !farmSyncPending) {
      return;
    }
    try {
      await _authApi.saveFarmSnapshot(token: token, snapshot: _farmSnapshot());
      await OfflineStore.markSynced();
      farmSyncPending = false;
      notifyListeners();
    } catch (_) {}
  }

  Future<void> _pullRemoteFarmIfAny() async {
    final String? token = _sessionToken;
    if (token == null) {
      return;
    }
    try {
      final Map<String, dynamic>? remote = await _authApi.loadFarmSnapshot(token);
      if (remote == null || remote.isEmpty) {
        await _pushFarmIfDirty();
        return;
      }
      final String localUpdated = (_farmSnapshot()['updatedAt'] as String?) ?? '';
      final String remoteUpdated = remote['updatedAt'] as String? ?? '';
      final List<EggSale> keepSales = List<EggSale>.from(eggSales);
      final List<DetectionRecord> keepBoard = detectionRecords;
      final List<InventoryItem> keepInventory =
          List<InventoryItem>.from(inventoryItems);
      if (remoteUpdated.compareTo(localUpdated) > 0) {
        _applyFarmSnapshot(remote);
      } else {
        // Still merge sales/inventory ledgers so seller updates reach admin.
        final Object? remoteSales = remote['eggSales'];
        if (remoteSales is List) {
          eggSales = _mergeEggSales(
            eggSales,
            remoteSales
                .whereType<Map>()
                .map(
                  (Map<dynamic, dynamic> item) =>
                      EggSale.fromJson(Map<String, dynamic>.from(item)),
                )
                .toList(),
          );
        }
        final Object? remoteInventory = remote['inventory'];
        if (remoteInventory is List && remoteInventory.isNotEmpty) {
          final List<InventoryItem> incoming = remoteInventory
              .whereType<Map>()
              .map(
                (Map<dynamic, dynamic> item) =>
                    InventoryItem.fromJson(Map<String, dynamic>.from(item)),
              )
              .toList();
          if (incoming.isNotEmpty) {
            inventoryItems = incoming;
          }
        }
        final Object? remoteMoves = remote['movements'];
        if (remoteMoves is List && remoteMoves.isNotEmpty) {
          final Map<String, InventoryMovement> byId =
              <String, InventoryMovement>{};
          for (final InventoryMovement move in inventoryMovements) {
            byId[move.id] = move;
          }
          for (final Object? row in remoteMoves) {
            if (row is! Map) {
              continue;
            }
            final InventoryMovement move = InventoryMovement.fromJson(
              Map<String, dynamic>.from(row),
            );
            if (move.id.isNotEmpty) {
              byId.putIfAbsent(move.id, () => move);
            }
          }
          inventoryMovements = byId.values.toList()
            ..sort(
              (InventoryMovement a, InventoryMovement b) =>
                  b.timestamp.compareTo(a.timestamp),
            );
        }
      }
      eggSales = _mergeEggSales(keepSales, eggSales);
      if (keepBoard.isNotEmpty) {
        detectionRecords = _mergeDetectionRecords(keepBoard, detectionRecords);
      }
      // Seller desks often have empty default stock — don't wipe admin inventory.
      if (isSales &&
          keepInventory.any((InventoryItem i) => i.quantity > 0) &&
          inventoryItems.every((InventoryItem i) => i.quantity <= 0)) {
        inventoryItems = keepInventory;
      }
      final bool gainedSales = eggSales.length > keepSales.length;
      if (gainedSales) {
        farmSyncPending = true;
        await _pushFarmIfDirty();
      } else {
        farmSyncPending = false;
      }
      notifyListeners();
    } catch (_) {}
  }

  Future<DemoUser> _respectSalesDesk(DemoUser user) async {
    // Role comes from Firebase (farm_users) via the auth API — no local override.
    return user;
  }

  /// Real Gmail only — reject Yahoo, Outlook, iCloud, .local, and any other host.
  static bool isRealGmail(String email) {
    final String normalized = email.trim().toLowerCase().replaceAll(
      RegExp(r'\.+$'),
      '',
    );
    if (normalized.isEmpty ||
        normalized.contains(' ') ||
        '@'.allMatches(normalized).length != 1) {
      return false;
    }
    final int at = normalized.indexOf('@');
    final String local = normalized.substring(0, at);
    final String domain = normalized.substring(at + 1);
    if (local.isEmpty ||
        local.startsWith('.') ||
        local.endsWith('.') ||
        local.contains('..') ||
        domain.isEmpty) {
      return false;
    }
    // Exact domain only — not yahoo.com, outlook.com, hotmail.com, etc.
    return domain == 'gmail.com' || domain == 'googlemail.com';
  }

  bool _isHardLoginAuthError(AuthException error) {
    return error.isMfaRequired ||
        error.isUnverified ||
        error.isUnauthorized ||
        error.code == 'gmail_required' ||
        error.code == 'account_disabled' ||
        error.code == 'rate_limited' ||
        error.code == 'email_delivery_failed' ||
        error.code == 'otp_delivery_failed' ||
        error.code == 'phone_required' ||
        error.code == 'invalid_phone';
  }

  bool _isSoftLoginTransportError(Object error) {
    if (error is AuthException) {
      return error.code == 'backend_unreachable' ||
          error.message.contains('429') ||
          error.message.contains('502') ||
          error.message.contains('503') ||
          error.message.contains('521') ||
          error.message.contains('530') ||
          error.message.contains('Failed to fetch') ||
          error.message.contains('Request failed') ||
          error.message.contains('TimeoutException');
    }
    final String text = error.toString();
    return text.contains('TimeoutException') ||
        text.contains('SocketException') ||
        text.contains('ClientException') ||
        text.contains('Failed host lookup') ||
        text.contains('Connection closed') ||
        text.contains('Connection reset');
  }

  Future<void> login({required String email, required String password}) async {
    if (!isRealGmail(email)) {
      throw AuthException(
        'Only @gmail.com accounts can access the Egg System. '
        'Yahoo, Outlook, and other email providers are not allowed.',
        code: 'gmail_required',
      );
    }
    // Worker first (usually fastest), then tunnel. Auth can take 10-20s because
    // MFA email/SMS + Firestore run on the farm PC — never use a 6s cutoff.
    final List<String> loginBases = <String>[
      ApiConfig.workersFarmUrl,
      ApiConfig.farmTunnelUrl,
      if (backendBaseUrl.trim().startsWith('https://')) backendBaseUrl.trim(),
      if (ApiConfig.isHostedHttpsWeb) ApiConfig.apiBaseUrl,
    ].where((String u) => u.startsWith('https://')).toSet().toList();

    // Device trust skips MFA for 15 days — look up by email so switching
    // between Admin / Worker / Sales on the same device keeps every account trusted.
    String? trustToken;
    try {
      trustToken = await SecureSessionStore.readDeviceTrust(email: email)
          .timeout(const Duration(seconds: 3));
    } catch (_) {
      trustToken = null;
    }

    Object? lastError;
    const Duration loginTimeout = Duration(seconds: 30);
    for (final String base in loginBases) {
      backendBaseUrl = base;
      _authApi = AuthApi(baseUrl: backendBaseUrl);
      try {
        final AuthLoginResult result = await _authApi.login(
          email: email,
          password: password,
          deviceTrustToken: trustToken,
          timeout: loginTimeout,
        );
        final DemoUser user = await _respectSalesDesk(
          DemoUser.fromJson(result.user),
        );
        _applySession(user, result.session);
        backendReachable = true;
        // Await local persist so a hard refresh right after sign-in keeps
        // the session + 15-day MFA device trust.
        try {
          await _persistSession(result.session.token);
          await _persistDeviceTrust(result.deviceTrust, email: user.email);
          await _persistCachedUser();
          await OfflineStore.clearLocalAccounts();
        } catch (_) {}
        unawaited(
          _finishLoginInBackground(email: email, password: password),
        );
        return;
      } on AuthException catch (error) {
        if (_isHardLoginAuthError(error)) {
          backendReachable = true;
          rethrow;
        }
        if (_isSoftLoginTransportError(error)) {
          lastError = error;
          continue;
        }
        rethrow;
      } catch (error) {
        lastError = error;
        continue;
      }
    }
    throw AuthException(
      'Farm connection is unstable right now. Wait a few seconds and try '
      'again — the tunnel usually recovers automatically.'
      '${lastError == null ? '' : ' ($lastError)'}',
      code: 'backend_unreachable',
    );
  }

  Future<void> completeLoginWithCode(
    String code, {
    String? password,
  }) async {
    // Prefer the base already used for password login — avoid a slow rediscover.
    if (backendBaseUrl.trim().isEmpty || !backendReachable) {
      backendBaseUrl = ApiConfig.apiBaseUrl;
      _authApi = AuthApi(baseUrl: backendBaseUrl);
      unawaited(connectBackend(silent: true));
    }
    final String digits = code.replaceAll(RegExp(r'\D'), '');
    late final AuthLoginResult result;
    try {
      result = await _authApi.verifyLogin(digits);
    } on AuthException {
      rethrow;
    } catch (error) {
      throw AuthException(
        'Can’t connect right now. Check your internet and try again.',
        code: 'backend_unreachable',
      );
    }
    late final DemoUser user;
    try {
      user = await _respectSalesDesk(DemoUser.fromJson(result.user));
    } catch (_) {
      throw AuthException(
        'You’re signed in, but we couldn’t load your profile. Please try again.',
        code: 'profile_parse_failed',
      );
    }
    _applySession(user, result.session);
    backendReachable = true;
    // Await persist before return — hard refresh must not lose session/trust.
    try {
      await _persistSession(result.session.token);
      await _persistDeviceTrust(result.deviceTrust, email: user.email);
      await _persistCachedUser();
      await OfflineStore.clearLocalAccounts();
    } catch (_) {}
    if (password != null && password.isNotEmpty) {
      unawaited(
        _finishLoginInBackground(email: user.email, password: password),
      );
    } else {
      unawaited(() async {
        try {
          await _pullRemoteFarmIfAny().timeout(const Duration(seconds: 8));
        } catch (_) {}
      }());
    }
  }

  Future<AuthMailResult> signup({
    required String name,
    required String email,
    required String password,
    String role = 'worker',
  }) async {
    if (!isRealGmail(email)) {
      throw AuthException(
        'Only @gmail.com accounts can access the Egg System. '
        'Yahoo, Outlook, and other email providers are not allowed.',
        code: 'gmail_required',
      );
    }
    final bool online = await connectBackend(silent: true);
    if (!online) {
      throw AuthException(
        'Cannot reach the Cloudflare farm API. Start the farm PC origin + tunnel, then create the account.',
        code: 'backend_unreachable',
      );
    }
    final AuthMailResult result = await _authApi.signup(
      name: name,
      email: email,
      password: password,
      role: role,
    );
    final AuthMailResult effective = result;
    if (effective.signedIn) {
      final DemoUser user = DemoUser.fromJson(effective.user!);
      await _persistSession(effective.session!.token);
      _applySession(user, effective.session!);
      backendReachable = true;
      await _persistCachedUser();
      await OfflineStore.clearLocalAccounts();
      await _pullRemoteFarmIfAny();
    }
    // Also mirror into Firebase Auth so the account appears in the console.
    try {
      if (Firebase.apps.isNotEmpty) {
        await firebase_auth.FirebaseAuth.instance
            .createUserWithEmailAndPassword(email: email, password: password);
      }
    } catch (_) {
      try {
        if (Firebase.apps.isNotEmpty) {
          await firebase_auth.FirebaseAuth.instance
              .signInWithEmailAndPassword(email: email, password: password);
        }
      } catch (_) {}
    }
    return effective;
  }

  /// Admin directory of real Gmail accounts (Firebase farm_users).
  Future<List<DemoUser>> listFarmAccounts() async {
    final String? token = _sessionToken;
    if (token == null || token.isEmpty || _isLocalSessionToken(token)) {
      throw AuthException(
        'Sign in online as admin to load accounts.',
        code: 'backend_unreachable',
      );
    }
    final List<Map<String, dynamic>> rows = await _authApi.listUsers(token);
    return rows.map(DemoUser.fromJson).toList();
  }

  Future<DemoUser> updateFarmAccount({
    required String email,
    String? role,
    bool? disabled,
    String? phone,
    String? otpChannel,
  }) async {
    final String? token = _sessionToken;
    if (token == null || token.isEmpty || _isLocalSessionToken(token)) {
      throw AuthException(
        'Sign in online as admin to manage accounts.',
        code: 'backend_unreachable',
      );
    }
    final Map<String, dynamic> body = await _authApi.adminUpdateUser(
      token: token,
      email: email,
      role: role,
      disabled: disabled,
      phone: phone,
      otpChannel: otpChannel,
    );
    final Object? user = body['user'];
    if (user is! Map) {
      throw AuthException(
        body['message'] as String? ?? 'Update failed.',
        code: body['code'] as String?,
      );
    }
    return DemoUser.fromJson(Map<String, dynamic>.from(user));
  }

  Future<Map<String, dynamic>> fetchOtpSetupStatus() async {
    try {
      final Map<String, dynamic> health = await _authApi.fetchAuthHealth();
      final Object? otp = health['otp'];
      if (otp is Map) {
        return Map<String, dynamic>.from(otp);
      }
      return health;
    } catch (_) {
      return <String, dynamic>{
        'philsmsConfigured': false,
        'philsmsReady': false,
        'philsmsSetupHint':
            'Can’t reach the farm to check SMS setup. Start the backend and try again.',
      };
    }
  }

  Future<String> sendPhilsmsTestSms({String? phone}) async {
    final String? token = _sessionToken;
    if (token == null || token.isEmpty || _isLocalSessionToken(token)) {
      throw AuthException(
        'Sign in online as admin to test SMS.',
        code: 'backend_unreachable',
      );
    }
    final Map<String, dynamic> body = await _authApi.adminPhilsmsTest(
      token: token,
      phone: phone,
    );
    return body['message'] as String? ?? 'Test SMS sent.';
  }

  Future<DemoUser> updateMyPhoneAndOtp({
    String? phone,
    String? otpChannel,
  }) async {
    final String? token = _sessionToken;
    if (token == null || token.isEmpty || _isLocalSessionToken(token)) {
      throw AuthException(
        'Sign in online to update your mobile / sign-in code channel.',
        code: 'backend_unreachable',
      );
    }
    final Map<String, dynamic> body = await _authApi.updatePhone(
      token: token,
      phone: phone,
      otpChannel: otpChannel,
    );
    final Object? user = body['user'];
    if (user is! Map) {
      throw AuthException(
        body['message'] as String? ?? 'Update failed.',
        code: body['code'] as String?,
      );
    }
    final DemoUser updated =
        await _respectSalesDesk(DemoUser.fromJson(Map<String, dynamic>.from(user)));
    _currentUser = updated;
    unawaited(_persistCachedUser());
    notifyListeners();
    return updated;
  }

  /// Admin creates a worker in Firebase. Returns status + verification code to share.
  Future<({String message, String? verificationCode, bool emailSent, bool smsSent})>
      createWorkerAccount({
    required String name,
    required String email,
    required String password,
    required String phone,
    String otpChannel = 'gmail',
  }) async {
    return _adminCreateFarmAccount(
      name: name,
      email: email,
      password: password,
      phone: phone,
      role: 'worker',
      otpChannel: otpChannel,
    );
  }

  /// Admin creates a sales-only account in Firebase (not auto-verified).
  Future<({String message, String? verificationCode, bool emailSent, bool smsSent})>
      createSalesAccount({
    required String name,
    required String email,
    required String password,
    required String phone,
    String otpChannel = 'gmail',
  }) async {
    return _adminCreateFarmAccount(
      name: name,
      email: email,
      password: password,
      phone: phone,
      role: 'sales',
      otpChannel: otpChannel,
    );
  }

  Future<({String message, String? verificationCode, bool emailSent, bool smsSent})>
      _adminCreateFarmAccount({
    required String name,
    required String email,
    required String password,
    required String phone,
    required String role,
    String otpChannel = 'gmail',
  }) async {
    if (!isRealGmail(email)) {
      throw AuthException(
        'Only @gmail.com accounts can access the Egg System. '
        'Yahoo, Outlook, and other email providers are not allowed.',
        code: 'gmail_required',
      );
    }
    final String channel =
        otpChannel.trim().toLowerCase() == 'sms' ? 'sms' : 'gmail';
    if (channel == 'sms' && phone.trim().isEmpty) {
      throw AuthException(
        'SMS registration requires a Philippine mobile (09XXXXXXXXX).',
        code: 'phone_required',
      );
    }
    final String? token = _sessionToken;
    if (token == null || token.isEmpty || _isLocalSessionToken(token)) {
      throw AuthException(
        'Sign in as admin first. Accounts are stored in Firebase only.',
        code: 'backend_unreachable',
      );
    }
    final bool online = await connectBackend(silent: true);
    if (!online) {
      throw AuthException(
        'Cannot reach the farm server. Accounts are stored in Firebase only.',
        code: 'backend_unreachable',
      );
    }
    final AuthMailResult result = await _authApi.adminCreateUser(
      token: token,
      name: name,
      email: email,
      password: password,
      phone: phone,
      role: role,
      otpChannel: channel,
    );
    final String? code = (result.verificationCode ?? '').trim().isEmpty
        ? null
        : result.verificationCode!.trim();
    return (
      message: result.message,
      verificationCode: code,
      emailSent: result.emailSent,
      smsSent: result.smsSent,
    );
  }

  Future<String> verifyEmail(String token) => _authApi.verifyEmail(token);

  Future<AuthMailResult> resendVerification(String email, {String? password}) {
    return _authApi.resendVerification(email, password: password);
  }

  /// After the user opens the Firebase verification link in Gmail.
  Future<void> confirmFirebaseEmail({
    required String email,
    required String password,
  }) async {
    if (!isRealGmail(email)) {
      throw AuthException(
        'Only @gmail.com accounts can access the Egg System. '
        'Yahoo, Outlook, and other email providers are not allowed.',
        code: 'gmail_required',
      );
    }
    final result = await _authApi.confirmFirebaseEmail(
      email: email,
      password: password,
    );
    final DemoUser user = await _respectSalesDesk(
      DemoUser.fromJson(result.user),
    );
    await _persistSession(result.session.token);
    _applySession(user, result.session);
    backendReachable = true;
    await _persistCachedUser();
    await OfflineStore.saveLocalAccount(
      email: email,
      password: password,
      role: appRoleName(user.role),
      name: user.name,
    );
    unawaited(
      _finishLoginInBackground(email: email, password: password),
    );
  }

  Future<String> forgotPassword(String email) {
    if (!isRealGmail(email)) {
      throw AuthException(
        'Only @gmail.com accounts can access the Egg System. '
        'Yahoo, Outlook, and other email providers are not allowed.',
        code: 'gmail_required',
      );
    }
    return _authApi.forgotPassword(email);
  }

  Future<String> resetPassword({
    required String token,
    required String password,
  }) {
    return _authApi.resetPassword(token: token, password: password);
  }

  Future<void> changePassword({
    required String currentPassword,
    required String newPassword,
  }) async {
    final String? token = _sessionToken;
    if (token == null) {
      throw AuthException('Session expired or invalid', code: 'unauthorized');
    }
    try {
      final Map<String, dynamic> user = await _authApi.changePassword(
        token: token,
        currentPassword: currentPassword,
        newPassword: newPassword,
      );
      if (user.isNotEmpty) {
        _currentUser = DemoUser.fromJson(user);
        notifyListeners();
      }
    } on AuthException catch (error) {
      if (error.isUnauthorized) {
        await signOut();
      }
      rethrow;
    }
  }

  Future<void> signOut() async {
    final String? token = _sessionToken;
    final bool hadSession = _currentUser != null || token != null;
    _clearSession(notify: true);
    await SecureSessionStore.clear();
    final SharedPreferences prefs = await SharedPreferences.getInstance();
    await prefs.remove(_sessionStorageKey);
    await OfflineStore.clearCachedUser();
    if (!_isLocalSessionToken(token)) {
      await _authApi.logout(token);
    }
    try {
      if (Firebase.apps.isNotEmpty) {
        await firebase_auth.FirebaseAuth.instance.signOut();
      }
    } catch (_) {}
    if (hadSession) {
      onUnauthenticated?.call();
    }
  }

  static bool _isLocalSessionToken(String? token) {
    return token != null && token.startsWith('local-');
  }

  void _applySession(DemoUser user, AuthSession session) {
    _currentUser = user;
    _sessionToken = session.token;
    _sessionExpiresAt = session.expiresAt;
    _armSessionTimers(session.expiresAt);
    unawaited(_persistCachedUser());
    notifyListeners();
  }

  Future<void> _persistCachedUser() async {
    final DemoUser? user = _currentUser;
    final DateTime? expires = _sessionExpiresAt;
    if (user == null || expires == null) {
      return;
    }
    await OfflineStore.saveCachedUser(
      user: user.toJson(),
      expiresAt: expires.toIso8601String(),
    );
  }

  Future<void> _persistSession(String token) async {
    await SecureSessionStore.write(token);
    // Web: SecureSessionStore already mirrors into SharedPreferences.
    // Mobile: drop the legacy plaintext key after writing to secure storage.
    if (!kIsWeb) {
    final SharedPreferences prefs = await SharedPreferences.getInstance();
    await prefs.remove(_sessionStorageKey);
    }
  }

  Future<void> _persistDeviceTrust(
    AuthDeviceTrust? trust, {
    String? email,
  }) async {
    final String? token = trust?.token.trim();
    if (token == null || token.isEmpty) {
      return;
    }
    // Fixed 15-day window from MFA success — stored per email so switching
    // accounts on the same device does not overwrite another account's trust.
    await SecureSessionStore.writeDeviceTrust(
      token,
      email: email ?? _currentUser?.email,
      expiresAt: trust?.expiresAt,
    );
  }

  void _clearSession({required bool notify}) {
    _sessionExpiryTimer?.cancel();
    _sessionHeartbeatTimer?.cancel();
    _sessionExpiryTimer = null;
    _sessionHeartbeatTimer = null;
    _currentUser = null;
    _sessionToken = null;
    _sessionExpiresAt = null;
    if (notify) {
    notifyListeners();
    }
  }

  void _armSessionTimers(DateTime expiresAt) {
    _sessionExpiryTimer?.cancel();
    _sessionHeartbeatTimer?.cancel();
    final Duration remaining = expiresAt.difference(DateTime.now().toUtc());
    final bool localSession = _isLocalSessionToken(_sessionToken);
    if (remaining.isNegative || remaining == Duration.zero) {
      if (!backendReachable || localSession) {
        _sessionExpiresAt =
            DateTime.now().toUtc().add(const Duration(hours: 12));
        unawaited(_persistCachedUser());
        _armSessionTimers(_sessionExpiresAt!);
        return;
      }
      unawaited(signOut());
      return;
    }
    _sessionExpiryTimer = Timer(remaining, () {
      if (!backendReachable || _isLocalSessionToken(_sessionToken)) {
        _sessionExpiresAt =
            DateTime.now().toUtc().add(const Duration(hours: 12));
        unawaited(_persistCachedUser());
        _armSessionTimers(_sessionExpiresAt!);
        return;
      }
      unawaited(signOut());
    });
    if (localSession) {
      return;
    }
    _sessionHeartbeatTimer = Timer.periodic(
      const Duration(seconds: 45),
      (_) => unawaited(_heartbeatSession()),
    );
  }

  Future<void> _heartbeatSession() async {
    final String? token = _sessionToken;
    if (token == null || _isLocalSessionToken(token)) {
      return;
    }
    try {
      final result = await _authApi.me(token);
      _currentUser = await _respectSalesDesk(DemoUser.fromJson(result.user));
      _sessionExpiresAt = result.session.expiresAt;
      notifyListeners();
    } on AuthException catch (error) {
      if (error.isUnauthorized) {
        await signOut();
      }
    } catch (_) {
      // Ignore transient network errors; expiry timer still enforces logout.
    }
  }

  Future<({List<int> bytes, String fileName})> exportFarmBackupZip() async {
    final String? token = _sessionToken;
    if (token == null || token.isEmpty || _isLocalSessionToken(token)) {
      throw AuthException(
        'Sign in online as admin to download a backup.',
        code: 'backend_unreachable',
      );
    }
    if (!isAdmin) {
      throw AuthException('Admin access required.', code: 'forbidden');
    }
    return _authApi.downloadFarmBackupZip(token);
  }

  Future<Map<String, dynamic>> restoreFarmBackup(
    Map<String, dynamic> backup,
  ) async {
    final String? token = _sessionToken;
    if (token == null || token.isEmpty || _isLocalSessionToken(token)) {
      throw AuthException(
        'Sign in online as admin to restore a backup.',
        code: 'backend_unreachable',
      );
    }
    if (!isAdmin) {
      throw AuthException('Admin access required.', code: 'forbidden');
    }
    final Map<String, dynamic> result = await _authApi.restoreFarmBackup(
      token: token,
      backup: backup,
    );
    final Object? farm = result['farm'] ?? backup['farm'];
    if (farm is Map) {
      _replaceFarmSnapshot(Map<String, dynamic>.from(farm));
      await OfflineStore.saveFarm(Map<String, dynamic>.from(farm));
      await OfflineStore.markSynced();
      farmSyncPending = false;
    }
    refreshOperationalNotifications();
    notifyListeners();
    return result;
  }

  /// Full replace used by admin restore (unlike merge `_applyFarmSnapshot`).
  void _replaceFarmSnapshot(Map<String, dynamic> stored) {
    productionRecords = (stored['production'] as List<dynamic>? ?? <dynamic>[])
        .whereType<Map>()
        .map((Map<dynamic, dynamic> row) =>
            ProductionRecord.fromJson(Map<String, dynamic>.from(row)))
        .toList();
    gradingRecords = (stored['grading'] as List<dynamic>? ?? <dynamic>[])
        .whereType<Map>()
        .map((Map<dynamic, dynamic> row) =>
            GradingRecord.fromJson(Map<String, dynamic>.from(row)))
        .toList();
    inventoryItems = (stored['inventory'] as List<dynamic>? ?? <dynamic>[])
        .whereType<Map>()
        .map((Map<dynamic, dynamic> row) =>
            InventoryItem.fromJson(Map<String, dynamic>.from(row)))
        .toList();
    inventoryZones = (stored['zones'] as List<dynamic>? ?? <dynamic>[])
        .whereType<Map>()
        .map((Map<dynamic, dynamic> row) =>
            InventoryZone.fromJson(Map<String, dynamic>.from(row)))
        .toList();
    inventoryMovements = (stored['movements'] as List<dynamic>? ?? <dynamic>[])
        .whereType<Map>()
        .map((Map<dynamic, dynamic> row) =>
            InventoryMovement.fromJson(Map<String, dynamic>.from(row)))
        .toList();
    inventoryDevices = (stored['devices'] as List<dynamic>? ?? <dynamic>[])
        .whereType<Map>()
        .map((Map<dynamic, dynamic> row) =>
            InventoryDevice.fromJson(Map<String, dynamic>.from(row)))
        .toList();
    workerTodayCollection = stored['workerTodayCollection'] as int? ?? 0;
    deletedEggSaleIds = <String>{
      ...(stored['deletedEggSaleIds'] as List<dynamic>? ?? <dynamic>[])
          .map((Object? e) => e.toString())
          .where((String e) => e.isNotEmpty),
    };
    eggSales = (stored['eggSales'] as List<dynamic>? ?? <dynamic>[])
        .whereType<Map>()
        .map((Map<dynamic, dynamic> row) =>
            EggSale.fromJson(Map<String, dynamic>.from(row)))
        .where((EggSale sale) => !deletedEggSaleIds.contains(sale.id))
        .toList();
    todayTrayStockDate = stored['todayTrayStockDate'] as String? ?? '';
    todayTrayStockSet = stored['todayTrayStockSet'] as int? ?? 0;
    liveGoodEggs = stored['liveGoodEggs'] as int? ?? 0;
    liveCrackedEggs = stored['liveCrackedEggs'] as int? ?? 0;
    liveDirtyEggs = stored['liveDirtyEggs'] as int? ?? 0;
    liveCountersDate = stored['liveCountersDate'] as String? ?? '';
    detectionRecords = (stored['detectionRecords'] as List<dynamic>? ?? <dynamic>[])
        .whereType<Map>()
        .map((Map<dynamic, dynamic> row) =>
            DetectionRecord.fromJson(Map<String, dynamic>.from(row)))
        .toList();
    reconcileLinkedEggStock();
  }
}
