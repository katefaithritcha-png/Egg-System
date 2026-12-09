import 'dart:async';
// ignore: deprecated_member_use, avoid_web_libraries_in_flutter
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
  bool _mjpegLive = false;
  int _mjpegMisses = 0;
  DateTime _lastPaint = DateTime.now();
  bool _jpgInFlight = false;
  double _lastBoxW = 0;
  double _lastBoxH = 0;
  int _mjpegRemount = 0;
  String? _localLoopbackBase;

  String get _baseCam {
    if (_localLoopbackBase != null && _localLoopbackBase!.isNotEmpty) {
      return _localLoopbackBase!;
    }
    final String u = widget.streamUrl
        .replaceFirst(RegExp(r'/live\.mjpeg.*$'), '')
        .replaceFirst(RegExp(r'/live\.jpg.*$'), '')
        .replaceFirst(RegExp(r'/stream/?$'), '')
        .replaceFirst(RegExp(r'\?.*$'), '');
    if (u.startsWith('http')) {
      return u;
    }
    // Live media prefers named tunnel when remote (avoids Worker free-tier 429).
    if (ApiConfig.isHostedHttpsWeb) {
      return ApiConfig.liveCamBaseUrl;
    }
    return u;
  }

  /// When viewing the hosted HTTPS dashboard on the farm PC itself, Chrome/Edge
  /// permits http://127.0.0.1 loopback (W3C Secure Context). Using 127.0.0.1
  /// avoids uploading & downloading video through Cloudflare over the same 2.4 GHz
  /// Wi-Fi repeater — eliminating internet round-trip lag and freeing Wi-Fi airtime!
  Future<void> _probeLocalLoopback() async {
    if (!ApiConfig.isHostedHttpsWeb) return;
    try {
      final html.HttpRequest req = await html.HttpRequest.request(
        'http://127.0.0.1:8000/health',
        method: 'GET',
      ).timeout(const Duration(milliseconds: 1200));
      if (!_run || !mounted) return;
      if (req.status == 200 && _localLoopbackBase != 'http://127.0.0.1:8000') {
        _localLoopbackBase = 'http://127.0.0.1:8000';
        _mjpegMisses = 0;
        _jpgInFlight = false;
        if (_useJpgPoll) {
          _useJpgPoll = widget.pollSnapshots;
          _jpgPoll?.cancel();
        }
        if (_useJpgPoll) {
          _startJpgPoll();
        } else {
          _attachMjpeg(remount: true);
        }
      }
    } catch (_) {
      // Remote device (phone / off-site PC) — keep Cloudflare tunnel stream seamlessly.
    }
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
    // High-quality async decode for crisp, zero-jank OV5640 motion.
    img.setAttribute('decoding', 'async');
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

  bool get _isRemoteTunnel =>
      ApiConfig.isHostedHttpsWeb &&
      (_localLoopbackBase == null || _localLoopbackBase!.isEmpty);

  void _notePaint([_]) {
    _lastPaint = DateTime.now();
    _mjpegMisses = 0;
    _jpgInFlight = false;
    if (!_useJpgPoll) {
      _mjpegLive = true;
    } else if (_run && mounted) {
      // Immediate back-to-back chaining on /live.jpg — zero buffering delay.
      Future<void>.delayed(Duration.zero, () {
        if (_run && mounted && _useJpgPoll) {
          _attachJpg();
        }
      });
    }
  }

  void _attachMjpeg({bool remount = false}) {
    final html.ImageElement? image = _image;
    if (image == null || _useJpgPoll) return;
    _mjpegLive = false;
    _lastPaint = DateTime.now();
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

  DateTime? _jpgPollSince;

  void _startJpgPoll() {
    _useJpgPoll = true;
    _mjpegLive = false;
    _jpgPollSince = DateTime.now();
    _jpgPoll?.cancel();
    _attachJpg();
    // Safety backup tick if a frame stalls; normal cadence is driven by _notePaint chaining.
    _jpgPoll = Timer.periodic(const Duration(milliseconds: 200), (_) {
      if (!_run || !mounted) return;
      // Only retry continuous /live.mjpeg on direct LAN/loopback — remote Cloudflare
      // tunnel stays on /live.jpg so HTTP/2 edge buffering can never cause multi-second delay.
      if (!widget.pollSnapshots &&
          !_isRemoteTunnel &&
          _jpgPollSince != null &&
          DateTime.now().difference(_jpgPollSince!).inSeconds >= 15) {
        _useJpgPoll = false;
        _mjpegMisses = 0;
        _jpgInFlight = false;
        _jpgPoll?.cancel();
        _attachMjpeg(remount: true);
        return;
      }
      _attachJpg();
    });
  }

  void _armWatchdog() {
    _watchdog?.cancel();
    _watchdog = Timer.periodic(const Duration(milliseconds: 600), (_) {
      if (!_run || !mounted) return;
      final html.ImageElement? image = _image;
      if (image == null) return;
      final int stallMs = DateTime.now().difference(_lastPaint).inMilliseconds;
      if (_useJpgPoll || widget.pollSnapshots) {
        if (stallMs > 700) {
          _jpgInFlight = false;
          _attachJpg();
        }
        return;
      }
      // Chrome/Edge only fires img.onLoad on the FIRST multipart MJPEG frame.
      // Once _mjpegLive is true, let continuous MJPEG stream smoothly without false remounts.
      if (_mjpegLive) {
        return;
      }
      if (stallMs > 4000) {
        _mjpegMisses += 1;
        if (_mjpegMisses >= 2) {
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
    // On remote HTTPS (Cloudflare Tunnel), use back-to-back /live.jpg polling so
    // HTTP/2 proxy buffering never queues up 2-5s of stale MJPEG frames.
    // If on the farm PC itself, _probeLocalLoopback() upgrades instantly to 127.0.0.1 MJPEG.
    _useJpgPoll = widget.pollSnapshots || _isRemoteTunnel;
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
        _mjpegLive = false;
        if (!_useJpgPoll) {
          _mjpegMisses += 1;
          if (_mjpegMisses >= 2) {
            _startJpgPoll();
          } else {
            Future<void>.delayed(const Duration(milliseconds: 400), () {
              if (_run && mounted && !_useJpgPoll) {
                _attachMjpeg(remount: true);
              }
            });
          }
        } else {
          Future<void>.delayed(const Duration(milliseconds: 150), () {
            if (_run && mounted && _useJpgPoll) {
              _attachJpg();
            }
          });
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
      unawaited(_probeLocalLoopback());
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
