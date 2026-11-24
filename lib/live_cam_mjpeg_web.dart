import 'dart:async';
import 'dart:html' as html;
import 'dart:ui_web' as ui_web;

import 'package:flutter/material.dart';

import 'api_config.dart';

class LiveCamMjpeg extends StatefulWidget {
  const LiveCamMjpeg({
    super.key,
    required this.streamUrl,
    this.pollSnapshots = false,
    this.exposure = 1.0,
  });

  final String streamUrl;

  /// When true, skip MJPEG and poll /live.jpg.
  final bool pollSnapshots;

  /// Phone-camera-style light slider (display only). 1.0 = backend default.
  final double exposure;

  @override
  State<LiveCamMjpeg> createState() => _LiveCamMjpegState();
}

class _LiveCamMjpegState extends State<LiveCamMjpeg> {
  late final String _viewType;
  html.ImageElement? _image;
  html.DivElement? _root;
  bool _run = true;
  Timer? _watchdog;
  Timer? _jpgPoll;
  bool _useJpgPoll = false;
  int _mjpegMisses = 0;
  DateTime _lastPaint = DateTime.now();
  bool _jpgInFlight = false;
  double _lastBoxW = 0;
  double _lastBoxH = 0;
  int _mjpegRemount = 0;

  String get _baseCam {
    final String u = widget.streamUrl
        .replaceFirst(RegExp(r'/live\.mjpeg.*$'), '')
        .replaceFirst(RegExp(r'/live\.jpg.*$'), '')
        .replaceFirst(RegExp(r'/stream/?$'), '')
        .replaceFirst(RegExp(r'\?.*$'), '');
    if (u.startsWith('http')) {
      return u;
    }
    // Live media prefers named tunnel (avoids Worker free-tier 429 blackouts).
    if (ApiConfig.isHostedHttpsWeb) {
      return ApiConfig.liveCamBaseUrl;
    }
    return u;
  }

  /// Persistent MJPEG URL — cache-bust only on stall remount (avoids reconnect storms).
  String get _mjpegUrl {
    if (_mjpegRemount <= 0) {
      return '$_baseCam/live.mjpeg';
    }
    return '$_baseCam/live.mjpeg?r=$_mjpegRemount';
  }

  String get _jpgUrl =>
      '$_baseCam/live.jpg?t=${DateTime.now().millisecondsSinceEpoch}';

  /// Applies the UI light slider directly to the video element. Cheap and
  /// instant — no backend restart, no change to detection/evidence frames.
  void _applyExposure() {
    final html.ImageElement? img = _image;
    if (img == null) return;
    final double x = widget.exposure.clamp(0.55, 1.60);
    // Backend already rolls off LED glare, so a gentle linear lift is enough.
    final String f = (x - 1.0).abs() < 0.005
        ? 'none'
        : 'brightness(${x.toStringAsFixed(2)})';
    img.style
      ..setProperty('filter', f)
      ..setProperty('-webkit-filter', f);
  }

  void _plainCamStyle(html.ImageElement img) {
    img.style
      ..border = 'none'
      ..width = '100%'
      ..height = '100%'
      ..minWidth = '100%'
      ..minHeight = '100%'
      ..maxWidth = '100%'
      ..maxHeight = '100%'
      ..objectFit = 'contain'
      ..objectPosition = 'center'
      ..overflow = 'hidden'
      ..display = 'block'
      ..backgroundColor = '#211A16'
      ..pointerEvents = 'none'
      ..opacity = '1'
      ..transition = 'none'
      ..position = 'absolute'
      ..top = '0'
      ..left = '0';
    // Smooth downscale of higher-res Live frames.
    img.style.setProperty('image-rendering', 'auto');
    img.style.setProperty('filter', 'none');
    img.style.setProperty('-webkit-filter', 'none');
    img.draggable = false;
  }

  void _applyBoxSize(double w, double h) {
    final html.DivElement? root = _root;
    final html.ImageElement? img = _image;
    if (root == null || !w.isFinite || !h.isFinite || w < 8 || h < 8) {
      return;
    }
    // Skip DOM writes when size is unchanged — parent rebuilds are frequent.
    if ((w - _lastBoxW).abs() < 0.5 && (h - _lastBoxH).abs() < 0.5) {
      return;
    }
    _lastBoxW = w;
    _lastBoxH = h;
    final String ws = '${w.toStringAsFixed(0)}px';
    final String hs = '${h.toStringAsFixed(0)}px';
    root.style
      ..width = ws
      ..height = hs
      ..minWidth = ws
      ..minHeight = hs
      ..position = 'relative'
      ..overflow = 'hidden';
    if (img != null) {
      img.style
        ..width = ws
        ..height = hs
        ..minWidth = ws
        ..minHeight = hs;
    }
  }

  void _notePaint([_]) {
    _lastPaint = DateTime.now();
    _mjpegMisses = 0;
    _jpgInFlight = false;
  }

  void _attachMjpeg({bool remount = false}) {
    final html.ImageElement? image = _image;
    if (image == null || _useJpgPoll) return;
    if (remount) {
      _mjpegRemount += 1;
    }
    image.src = _mjpegUrl;
  }

  void _attachJpg() {
    final html.ImageElement? image = _image;
    if (image == null) return;
    // Don't stack requests — that made motion stutter/lag.
    if (_jpgInFlight) return;
    _jpgInFlight = true;
    image.src = _jpgUrl;
  }

  void _startJpgPoll() {
    _useJpgPoll = true;
    _jpgPoll?.cancel();
    _attachJpg();
    // Hosted: ~6–8 FPS polls (match soft-CIF CAM). Faster floods tunnel lag.
    final int periodMs = ApiConfig.isHostedHttpsWeb ? 140 : 120;
    _jpgPoll = Timer.periodic(Duration(milliseconds: periodMs), (_) {
      if (!_run || !mounted) return;
      _attachJpg();
    });
  }

  void _armWatchdog() {
    _watchdog?.cancel();
    _watchdog = Timer.periodic(const Duration(milliseconds: 500), (_) {
      if (!_run || !mounted) return;
      final html.ImageElement? image = _image;
      if (image == null) return;
      final int stallMs = DateTime.now().difference(_lastPaint).inMilliseconds;
      if (_useJpgPoll || widget.pollSnapshots) {
        if (stallMs > 500) {
          _jpgInFlight = false;
          _attachJpg();
        }
        return;
      }
      // Prefer persistent MJPEG — remount only after a real stall.
      final bool tunnelLive = ApiConfig.liveCamBaseUrl.contains(
        'eggsorting.site',
      );
      final int stallLimit = tunnelLive ? 2200 : 1200;
      if (stallMs > stallLimit) {
        _mjpegMisses += 1;
        if (_mjpegMisses >= (tunnelLive ? 3 : 2)) {
          _startJpgPoll();
          return;
        }
        _attachMjpeg(remount: true);
      }
    });
  }

  @override
  void initState() {
    super.initState();
    // Prefer continuous MJPEG even on hosted HTTPS (smoother motion).
    // Fall back to /live.jpg poll only if MJPEG stalls.
    _useJpgPoll = widget.pollSnapshots;
    _viewType =
        'live-cam-${identityHashCode(this)}-${DateTime.now().microsecondsSinceEpoch}';
    // ignore: undefined_prefixed_name
    ui_web.platformViewRegistry.registerViewFactory(_viewType, (int _) {
      final html.DivElement root = html.DivElement()
        ..style.width = '100%'
        ..style.height = '100%'
        ..style.overflow = 'hidden'
        ..style.position = 'relative'
        ..style.backgroundColor = '#211A16';
      _root = root;
      final html.ImageElement img = html.ImageElement();
      _plainCamStyle(img);
      img.onLoad.listen(_notePaint);
      img.onError.listen((_) {
        _jpgInFlight = false;
        if (!_useJpgPoll) {
          _startJpgPoll();
        } else {
          _attachJpg();
        }
      });
      _image = img;
      _applyExposure();
      root.append(img);
      return root;
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!_run) return;
      if (_useJpgPoll) {
        _startJpgPoll();
      } else {
        _attachMjpeg();
      }
      _armWatchdog();
    });
  }

  @override
  void didUpdateWidget(covariant LiveCamMjpeg oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.exposure != widget.exposure) {
      _applyExposure();
    }
    if (oldWidget.streamUrl != widget.streamUrl ||
        oldWidget.pollSnapshots != widget.pollSnapshots) {
      _lastPaint = DateTime.now();
      _jpgInFlight = false;
      _mjpegRemount = 0;
      if (_useJpgPoll || widget.pollSnapshots) {
        _attachJpg();
      } else {
        _attachMjpeg();
      }
    }
  }

  @override
  void dispose() {
    _run = false;
    _watchdog?.cancel();
    _jpgPoll?.cancel();
    _image = null;
    _root = null;
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) {
        final double w = constraints.maxWidth.isFinite
            ? constraints.maxWidth
            : 640;
        final double h = constraints.maxHeight.isFinite
            ? constraints.maxHeight
            : 360;
        // Only touch the platform view when the box size actually changes.
        if ((w - _lastBoxW).abs() >= 0.5 || (h - _lastBoxH).abs() >= 0.5) {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (_run) {
              _applyBoxSize(w, h);
            }
          });
        }
        return SizedBox(
          width: w,
          height: h,
          child: HtmlElementView(viewType: _viewType),
        );
      },
    );
  }
}
