# DATUMTRACE | Calibration

Revision 1.2 — proposed implementation baseline. Original plan content retained for traceability. Read `00-delivery.md` first; amendments override conflicting original requirements.

## Implementation requirements (proposed)
Add camera diagnostics before M1: enumerate Linux V4L2 devices, read supported controls/resolutions, show live grayscale histogram, save original lossless capture, report sharpness (variance of Laplacian, descriptive only), and empty-panel uniformity (p95−p5 divided by median intensity over measurement ROI). Zero median fails. Store actual negotiated resolution and actual read-back controls; unsupported controls are explicitly unknown, never reported locked. Use five independent hold-out views in addition to 25 training views; split before fitting; exclude bad training views only and report exclusions. Hold-out poses estimated with fixed K/dist and independent pose fitting; hold-out RMS ≤0.7 px. Deterministic plane holdout chosen from sorted corner ids with fixed seed, ensure spatial spread; fit only training points, RANSAC in mm, record inliers and errors. Reject degenerate H, insufficient coverage or nonfinite outputs. Board origin lower-left with Y up; explicitly convert OpenCV board coordinates once. Board printed surface must coincide with the measurement plane or offset be characterized; board backing thickness is not negligible. Verification uses a known independently measured flat reference with unambiguous endpoints; proposed first fixture is a rectangular plate and its specified long-side dimension (not arbitrary bounding box under rotation). Record session ID and reference feature. If verification fails or rig/controls change, mark stale; new session requires verification. No universal focus or thickness threshold without measured evidence.

## Revision 1.2 — work area amendment

Intrinsic and plane calibration remain full-frame. Work area cannot set scale, alter K/H or enlarge calibrated hull. During diagnostics raw-frame drafts are uncalibrated; reselect/confirm on undistorted view. Changes in resolution, focus, camera, pose or undistortion signature make stored ROI stale; H-only updates revalidate plane bounds. Measure empty-panel uniformity inside valid work area, label raw draft statistics. See `15-work-area.md`.

## Original plan reference

# 5. Capture and calibration

The measurement is only as good as the setup, so the setup is specified like a fixture: fixed geometry, locked camera settings, and a verification step that must pass before any export.

Physical setup

| Item | Specification | Check |
| --- | --- | --- |
| Camera mount | Rigid, camera optical axis perpendicular to the panel within about 1 degree; no cables loading the mount | Board corner spacing equal across the field within 0.5% |
| Field of view | Longest part dimension fills about 80% of the image width; for a 300 mm part the field is about 360 mm | Pixel size = field width / image width, logged in the profile |
| Backlight | Diffuse LED panel larger than the field of view, uniform within 10% across the field, warmed up 5 minutes | Histogram of an empty panel has one narrow peak |
| Plane | The panel surface; board and part both rest on it, same plane | Board lies flat under a straight edge |
| Camera settings | Manual focus, manual exposure, fixed gain and white balance, fixed resolution | Settings stored in the profile; profile invalid if they change |
| Exposure | Background at 230-250 gray level, part silhouette under 30 | Live histogram in the capture dialog |
| Reference artifacts | ChArUco board (12 x 9 squares, 20 mm, DICT_5X5_100) on a rigid flat backing; one independently measured reference length (gauge block or calibrated plate) | Board square size verified with calipers |

Step 1: intrinsic calibration (once per lens, focus and resolution)

Capture 25 views of the board at varied tilt (up to 30 degrees), distance and position, covering all four image corners.

Detect ChArUco corners with cv2.aruco.CharucoDetector; require at least 12 corners per view.

Run camera calibration with a rational-free model first (K, k1, k2, p1, p2); add k3 only if the hold-out error improves.

Remove views with a per-view error above 1.0 px and recalibrate.

Accept when overall RMS reprojection error is at most 0.5 px, corner coverage touches all image regions, and a hold-out set of 5 views stays within 0.7 px.

Save K, distortion, RMS, view count and image size to calibration.json.

Step 2: plane mapping (every time the camera pose changes)

Place the board flat on the panel, capture one image, undistort it.

Detect corners and fit a homography from image points to board millimetres with RANSAC; require at least 30 corners.

Hold out 20% of the corners from the fit and report their residual in mm.

Accept when the hold-out residual is at most 0.1 mm RMS and 0.25 mm max.

Save H, board specification and residuals to the profile.

Step 3: independent verification (every session)

Place the reference length on the plane, capture, measure it with the normal pipeline.

Accept when the error is at most 0.3 mm; otherwise the app marks the profile stale and blocks export.

Step 4: part capture

Remove the board without touching the camera or panel; place the part flat, away from the field edge by at least 10 mm.

Capture; the app compares the empty-panel histogram and flags a changed exposure or a moved camera (board marker drift beyond 0.2 px when a fixed marker row is present).

Pixel size and the accuracy floor. Pixel size is field width divided by image width: a 330 mm field on a 2592 px sensor gives about 0.13 mm per pixel, and a 150 mm field gives about 0.06 mm per pixel. Subpixel contours reduce edge localisation noise well below one pixel, but the accuracy claim for each part size is set only by the measured results of section 10.
