# TungLamvsAprilTag — hệ thống giám sát ô kho bằng nhiều camera

TungLamvsAprilTag chạy trên một PC trung tâm, đọc đồng thời nhiều camera IP qua
RTSP, nhận diện AprilTag 2D và tổng hợp thành một trạng thái duy nhất cho từng ô
kho. WebUI dùng để kỹ sư thiết lập và chẩn đoán; đầu ra tích hợp chính thức cho
FMS/server công ty là MQTT một chiều.

Phiên bản hiện tại là **0.9.0 Pilot**. Đây là checkpoint dùng cho thử nghiệm thực
địa trên Ubuntu trước khi chốt bản production 1.0. Thay đổi theo phiên bản được
ghi tại [`CHANGELOG.md`](CHANGELOG.md); số liệu chuẩn để so sánh tối ưu nằm tại
[`docs/performance-baseline.md`](docs/performance-baseline.md).

Nền tảng triển khai sản phẩm chính là **Ubuntu Server x86-64**. Windows được hỗ
trợ để phát triển, chẩn đoán và tạo bản portable, nhưng không phải nền tảng vận
hành mặc định của thiết bị server thương mại.

> WebUI production không dùng pose 3D, TF hay bộ bám một mục tiêu để quyết định
> trạng thái kho. Các chức năng đó nằm riêng trong `diagnostics/` để hiệu chuẩn
> và thử nghiệm kỹ thuật.

## Mục lục

- [Bắt đầu nhanh](#bắt-đầu-nhanh)
- [Nguyên lý và trạng thái kho](#nguyên-lý-và-trạng-thái-kho)
- [Kiến trúc xử lý](#kiến-trúc-xử-lý)
- [Camera, ROI và hiệu năng](#camera-roi-và-hiệu-năng)
- [Thiết lập kho và AprilTag](#thiết-lập-kho-và-apriltag)
- [WebUI và phân quyền](#webui-và-phân-quyền)
- [Cấu hình](#cấu-hình)
- [MQTT contract cho FMS](#mqtt-contract-cho-fms)
- [API nội bộ](#api-nội-bộ)
- [Kiểm thử và đóng gói](#kiểm-thử-và-đóng-gói)
- [Phiên bản và dependency production](#phiên-bản-và-dependency-production)
- [Xử lý sự cố](#xử-lý-sự-cố)
- [Cấu trúc mã nguồn](#cấu-trúc-mã-nguồn)
- [Checklist triển khai](#checklist-triển-khai)

## Bắt đầu nhanh

### Yêu cầu

- Ubuntu Server x86-64 và Python 3.9 trở lên cho hệ thống production; Windows
  x64 và Python 3.9 trở lên dùng được trong môi trường phát triển.
- `ffmpeg` và `ffprobe` trong `PATH`. `ffprobe` cần thiết khi camera dùng
  `resolution_mode = "auto"` và hệ thống chưa biết độ phân giải native.
- Camera/PC có tuyến mạng đến cổng RTSP, thông thường là TCP 554.

### Cài và chạy production trên Ubuntu

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-dev build-essential ffmpeg libturbojpeg0
cd /opt/TungLamvsAprilTag
python3 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install --requirement requirements-production.lock
./.venv/bin/python -m pip install --no-deps .
cp config/monitoring.example.toml config/monitoring.toml
```

Không ghi token vào Git. Khi chạy thử trong terminal, truyền token qua biến môi
trường và bind LAN như sau:

```bash
export APRILTAG_WEBUI_TOKEN='<mat-khau-webui>'
export APRILTAG_CAMERA_ADMIN_TOKEN='<mat-khau-quan-tri-camera>'
./.venv/bin/python -m tunglam_apriltag.webui \
  --config config/monitoring.toml \
  --bind 0.0.0.0 \
  --port 8080 \
  --log-level INFO
```

Mở `http://<IPv4-của-server-Ubuntu>:8080`. Khi đưa vào vận hành lâu dài, dùng
`systemd`, file environment chỉ đọc được bởi tài khoản service và đường dẫn
tuyệt đối cho cấu hình/dữ liệu/log; không phụ thuộc terminal SSH.

Mẫu production nằm tại
[`packaging/systemd/tunglam-apriltag.service`](packaging/systemd/tunglam-apriltag.service)
và [`packaging/systemd/webui.env.example`](packaging/systemd/webui.env.example).
Unit chuẩn dùng `/opt/tunglam-apriltag`, tự chạy sau reboot, tự restart khi lỗi
và ghi log vào journal. Trước khi bật unit, phải bảo đảm không còn tiến trình
WebUI chạy tay giữ cổng 8080. Nếu tài khoản production không phải `aubot`, sửa
`User`, `Group` và quyền thư mục trước khi cài unit.

Trên thiết bị Ubuntu chuyên dụng, có thể cài
[`packaging/systemd/journald-appliance.conf`](packaging/systemd/journald-appliance.conf)
vào `/etc/systemd/journald.conf.d/60-tunglam-apriltag-appliance.conf`. Chính sách
này giới hạn toàn bộ journal của máy ở 512 MB, giữ trống tối thiểu 2 GB và xóa
log quá 14 ngày; không áp dụng nguyên trạng trên máy dùng chung nếu quản trị viên
cần chính sách log khác.

### Cài và chạy phát triển bằng PowerShell

```powershell
cd "C:\Users\Admin\Documents\STM32\TungLamvsAprilTag"
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item config\monitoring.example.toml config\monitoring.toml
```

Tùy chọn tăng tốc mã hóa JPEG bằng libjpeg-turbo trên Windows:

```powershell
& .\.venv\Scripts\python.exe -m pip install -e ".[fast-jpeg]"
```

Khi không có binding hoặc runtime tương thích, chương trình tự quay về
`cv2.imencode` và không làm dừng camera.

Chạy chỉ trên chính PC:

```powershell
$env:APRILTAG_WEBUI_TOKEN = "<mat-khau-webui>"
$env:APRILTAG_CAMERA_ADMIN_TOKEN = "<mat-khau-quan-tri-camera>"
& .\.venv\Scripts\python.exe -m tunglam_apriltag.webui `
  --config config\monitoring.toml `
  --bind 127.0.0.1 `
  --port 8080 `
  --log-level INFO
```

Mở <http://127.0.0.1:8080>.

Chạy để điện thoại hoặc máy khác trong LAN truy cập:

```powershell
$env:APRILTAG_WEBUI_TOKEN = "<mat-khau-webui>"
$env:APRILTAG_CAMERA_ADMIN_TOKEN = "<mat-khau-quan-tri-camera>"
& .\.venv\Scripts\python.exe -m tunglam_apriltag.webui `
  --config config\monitoring.toml `
  --bind 0.0.0.0 `
  --port 8080 `
  --log-level INFO
```

Trên điện thoại mở `http://<IPv4-của-PC>:8080`. Không nhập `0.0.0.0` hoặc
`127.0.0.1` trên điện thoại. Hai thiết bị phải có đường mạng tới nhau và Windows
Firewall phải cho phép TCP 8080 trên profile mạng đang dùng.

### Chạy bản portable Windows

Sao chép toàn bộ thư mục phát hành sang PC đích rồi chạy `Chay-WebUI.cmd`. File
CMD tự dùng PowerShell với `ExecutionPolicy Bypass`, hỏi hai mật khẩu và mặc định
bind LAN. Muốn chỉ cho PC hiện tại truy cập:

```powershell
.\Chay-WebUI.ps1 -NoLan
```

## Nguyên lý và trạng thái kho

Mỗi ô vật lý gắn với đúng một ID AprilTag. Thấy tag nghĩa là mặt ô đang lộ ra
(`EMPTY`); khi hàng che tag đủ lâu, ô chuyển `OCCUPIED`.

| Trạng thái | Điều kiện nghiệp vụ |
| --- | --- |
| `EMPTY` | Thấy đúng tag trong vùng quan sát và đủ bằng chứng xác nhận. |
| `OCCUPIED` | Ô từng được xác nhận trống; sau đó mọi camera khỏe liên quan đều có frame mới nhưng không thấy tag liên tục đủ thời gian xác nhận. |
| `UNKNOWN` | Khởi động chưa đủ bằng chứng, ô chưa gán camera hoặc đang chờ xác nhận. |
| `FAULT` | Không còn camera khỏe nào được gán để xác nhận ô. |

Policy mặc định trong `OccupancyPolicy`:

- Xác nhận `EMPTY`: 3 frame hợp lệ.
- Xác nhận `OCCUPIED`: mất tag liên tục 2 giây.
- Cửa sổ nhìn thấy: 5 frame, cần tối thiểu 3 phiếu.
- Khôi phục sau `FAULT` hoặc `OCCUPIED`: 2 frame.
- Decision margin tối thiểu: 35.
- Bằng chứng camera chỉ có hiệu lực trong 1 giây.

Hai trạng thái candidate (`EMPTY_CANDIDATE`, `OCCUPIED_CANDIDATE`) chỉ dùng nội
bộ. WebUI tiếp tục hiển thị trạng thái ổn định trước đó trong lúc chờ; MQTT mã
hóa candidate thành `UNKNOWN` để FMS không hành động quá sớm.

Quy tắc an toàn đa camera:

- Một camera khỏe thấy tag là bằng chứng dương và có thể xác nhận `EMPTY` dù
  camera khác không thấy.
- Chỉ suy ra `OCCUPIED` sau khi tất cả camera khỏe liên quan đều đã gửi frame mới
  và đều không thấy tag.
- Camera mất kết nối không bao giờ bị hiểu nhầm thành có hàng.
- Khi camera reconnect, bằng chứng thuộc kết nối cũ không được dùng cho sequence
  mới.
- Mọi camera detect mọi ID. Slot registry và ROI của view quyết định detection
  nào được phép cập nhật từng ô; `tag_ids` camera không phải bộ lọc nghiệp vụ.

`presence_timeout_s` hiện thuộc bộ chỉ mục hiện diện tương thích cũ; trạng thái
kho và MQTT production sử dụng `SlotStateEngine` cùng policy ở trên.

## Kiến trúc xử lý

```text
RTSP/webcam
  -> FFmpeg hoặc OpenCV camera source
  -> capture thread riêng từng camera
  -> bộ đệm latest-frame (không tích backlog)
  -> processing thread
  -> chế độ apriltag: crop ROI + detector C++/pupil-apriltags
  -> hoặc bit_match: warp reference đã scan + đọc cell BLACK/WHITE/UNKNOWN
  -> tạo bằng chứng visible/missing cho từng slot
  -> slot registry + camera view
  -> hợp nhất bằng chứng đa camera
  -> FSM EMPTY/OCCUPIED/UNKNOWN/FAULT
  -> trạng thái trực tiếp trên WebUI/API nội bộ + MQTT
```

Mỗi camera có ba thread độc lập:

1. `capture`: liên tục lấy frame và tự reconnect.
2. `processing`: chỉ lấy frame mới nhất để giữ latency thấp.
3. `preview`: chỉ JPEG-encode khi có browser đang xem.

`CameraMonitorManager` có supervisor riêng để đo tải toàn máy, lập kế hoạch
detector và restart worker lỗi/stale, không phụ thuộc vào việc browser có mở hay
không. Detection luôn chạy nền; preview không bật/tắt detector.

Native C++ đa nền tảng tối ưu hot path AprilTag và giải phóng GIL trong lúc
detect; Windows nạp `apriltag.dll`, còn Ubuntu nạp `libapriltag.so` đi kèm
`pupil-apriltags`. Phần quản lý camera, FSM, WebUI và MQTT vẫn là Python. Có thể
ép dùng backend Python để so sánh bằng:

```powershell
$env:APRILTAG_NATIVE_DETECTOR = "0"
```

```bash
export APRILTAG_NATIVE_DETECTOR=0
```

Telemetry `detector_backend` cho biết đang dùng `cpp` hay `python-ctypes`.

## Camera, ROI và hiệu năng

### Nguồn và reconnect

- RTSP ưu tiên FFmpeg; nguồn webcam/file hoặc khi thiếu FFmpeg dùng OpenCV.
- Trên Ubuntu production, FFmpeg ưu tiên hardware decode Linux phù hợp, gồm
  VAAPI khi thiết bị/driver hỗ trợ; backend thực tế xuất ở `decode_backend`.
- Trên Windows FFmpeg thử hardware decode phù hợp (`d3d11va`, `dxva2`, `qsv`,
  `cuda`) rồi tự fallback software.
- GPU chỉ hỗ trợ giải mã video. AprilTag detector vẫn dùng CPU.
- Mỗi camera reconnect độc lập nên một luồng lỗi không dừng các camera còn lại.
- Pipe rawvideo được đọc bằng reader riêng có watchdog. Nếu FFmpeg vẫn còn sống
  nhưng không xuất đủ một frame trong `camera_read_timeout_s`, chỉ tiến trình
  FFmpeg của camera đó bị đóng; worker chờ 2 giây rồi mở lại RTSP.

### Độ phân giải và FPS hợp lệ

Độ phân giải: `960×540`, `1280×720`, `1920×1080`, `2304×1296`, `2688×1520`,
`3840×2160`. FPS cấu hình hiện hỗ trợ `5`, `10`, `15`.

`resolution_mode = "auto"` lấy độ phân giải cao nhất/native của stream bằng
`ffprobe`. Chế độ thủ công không phóng to một stream vốn có độ phân giải thấp hơn.

### Luồng xem camera trên WebUI

Luồng nhận diện luôn dùng frame RTSP nguồn. Luồng xem WebUI là MJPEG độc lập,
chỉ resize/JPEG-encode khi thực sự có browser xem camera; đóng hoặc rời trang
camera sẽ giải phóng preview client mà không dừng nhận diện nền.

| Chế độ | Chiều rộng preview | JPEG | FPS preview |
| --- | ---: | ---: | ---: |
| `Tự động` | Điện thoại dùng `Mượt`, desktop dùng `Chất lượng cao` | Theo profile | Theo profile |
| `Mượt` | Tối đa 1280 px | 72 | Tối đa 10 FPS, lập lịch theo deadline |
| `Chất lượng cao` | Tối đa 1920 px | 80 | Tối đa 15 FPS, cân bằng độ mượt và tải hệ thống |
| `Nguyên bản` | Không resize | 82 | Tối đa 15 FPS, giữ nguyên kích thước nguồn |

Profile có giới hạn FPS dùng deadline tuyệt đối để giữ đúng tốc độ trung bình,
không dùng phép “chưa đủ khoảng cách thì bỏ” vì cách đó có thể biến nguồn 15 FPS
thành khoảng 7,5 FPS. Mỗi worker dùng latest-frame replacement nên browser chậm
không tạo backlog và không chặn capture/detector. `jpeg_latency_ms` và
`preview_clients` trong `/api/v1/metrics` dùng để kiểm chứng tải preview thực tế.

### ROI

- ROI lưu theo tỷ lệ chuẩn hóa `0..1`, không phải pixel.
- Detector thực sự chạy trên ảnh sau crop.
- Có thể cấu hình nhiều ROI qua `[[cameras.rois]]`.
- Tọa độ tag được dịch về frame nguồn trước khi ghép slot và vẽ overlay.
- Một ROI có thể preview patch crop; nhiều ROI dùng full frame để overlay không
  bị lệch.
- **Quét tự động toàn ảnh** chạy detector một lần để tìm mã, tạo ROI, bốn góc
  tham chiếu và gán Tag ID tương ứng.
- Chọn từng ROI trên ảnh để gán vào một vị trí kho cụ thể. Một camera không thể
  gán hai ROI cho cùng một vị trí; camera khác vẫn có thể quan sát chung vị trí đó.
- Với ROI vẽ tay nhưng mã vẫn nhìn thấy, gán ô kho trước rồi chọn **Xác nhận tự
  động trong vùng**. Detector chỉ
  xử lý phần crop đó, kiểm tra đúng Tag ID của ô và lưu reference theo tọa độ
  full frame mà không thay đổi hình chữ nhật ROI người dùng đã vẽ.
- Nếu hàng đang che mã, vẽ khung sát vị trí dự kiến của mã, gán ô kho rồi chọn
  **Tạo tham chiếu thủ công từ khung này**. Server tự lấy family, Tag ID và
  codeword từ cấu hình kho; người vận hành không nhập bit bằng tay. ROI làm việc
  được nới thêm biên, còn khung nét đứt giữ hình học mã dự kiến.
- Tham chiếu thủ công được lưu dưới trạng thái `PENDING_VERIFICATION`. Trong
  trạng thái này nó không được phát cả bằng chứng thấy mã lẫn mất mã, vì vậy
  không thể làm ô chuyển nhầm sang `EMPTY` hoặc `OCCUPIED`. Khi detector độc lập
  nhìn thấy đúng Tag ID, Hamming 0 và hình học ổn định, runtime chuyển view thành
  `RUNTIME_VERIFIED` và mới cho phép tham gia hợp nhất trạng thái kho.
- Quan hệ vị trí–camera là nhiều–nhiều: một vị trí có thể có 0, 1 hoặc nhiều
  camera. Tổng quan hiển thị camera đã gán và đánh dấu rõ vị trí chưa có camera.
- Scan lưu thêm bốn corners chuẩn hóa và codeword chuẩn theo từng
  `slot + camera`. Khi chọn `bit_match`, runtime so trực tiếp các bit còn đọc
  được với ID đã lưu và không tìm quad/decode lại mỗi frame.
- ROI chồng nhau được xử lý độc lập, vì vậy phần chồng làm tăng tải detector.

### So khớp bit chịu che khuất

`detector_mode` là lựa chọn runtime có hiệu lực trực tiếp, không tự fallback.
Trong chế độ `bit_match`, slot view quét tự động có trạng thái `ACTIVE`; view tạo
thủ công bắt đầu ở `PENDING_VERIFICATION`. View chưa hoàn tất commissioning
không phát bằng chứng và giữ trạng thái chưa xác định.

Mỗi data cell được lấy từ patch giữa cell và phân loại `BLACK`, `WHITE` hoặc
`UNKNOWN`. Chỉ số runtime gồm coverage, match, số bit đọc được/khớp/chưa rõ và
độ trễ matcher. Điểm ban đầu là:

```text
visibility = coverage_ratio × match_ratio³ × contrast_quality × sharpness_quality
```

Điểm trên chỉ dùng để debug chất lượng. Quyết định nhìn thấy dùng số bit khớp
tuyệt đối: mặc định `matched_bits >= 18`, cấu hình bằng
`bit_match_minimum_matched_bits`. Family có ít hơn 18 data bit phải khớp toàn bộ
số bit sẵn có. Coverage, match ratio, tương phản và độ nét không trực tiếp đổi
kết quả `Có/Không` nhưng vẫn được xuất để kỹ sư đánh giá chất lượng ảnh.

Mỗi view đã scan còn có bộ giám sát hình học độc lập chạy khoảng một lần mỗi
giây. Bộ này chỉ đo bốn góc sạch để phát hiện lệch tâm, xoay, đổi kích thước,
phối cảnh và mã ra khỏi ROI; nó không trực tiếp quyết định `EMPTY/OCCUPIED`.
Không lấy được bốn góc được ghi là `UNVERIFIABLE`, vì hàng thật che mã cũng tạo
ra hiện tượng này. Chỉ sai lệch `CHANGED` đã được xác nhận nhiều lần mới chặn
bằng chứng âm từ view đó: còn camera khác thì tiếp tục dùng camera khác, không
còn view tin cậy thì báo `FAULT`, tuyệt đối không suy diễn thành `OCCUPIED`.
Tổng quan hiển thị cảnh báo ngay trên camera khi hình học đạt `SUSPECT` hoặc
`CHANGED`; `UNVERIFIABLE` không tạo cảnh báo dịch chuyển vì có thể chỉ là hàng
đang che mã.

### Tái định vị toàn khung định kỳ

Mặc định mỗi 300 giây, mỗi camera bật lấy ba frame mới từ bộ đệm
`latest-frame` và chạy một lần quét AprilTag toàn ảnh chất lượng cao.
Chương trình không mở thêm kết nối RTSP. Một `slot + camera` chỉ được
cập nhật khi:

- đúng Tag ID đã gán xuất hiện duy nhất trong cả ba frame;
- cả ba lần đều có `Hamming = 0`, Decision Margin đủ ngưỡng;
- tâm, cạnh và bốn góc giữa ba frame nhất quán;
- vị trí mới khác đáng kể so với reference đang lưu, hoặc reference thủ
  công đang `PENDING_VERIFICATION`.

Khi đủ điều kiện, bốn góc và ROI có padding theo family được lưu
nguyên tử và reference chuyển thành `ACTIVE`. Nếu không thấy mã, thấy
trùng ID, mã chập chờn hoặc quét lỗi, cấu hình cũ được giữ nguyên
tuyệt đối và không phát bằng chứng `OCCUPIED`. Debug camera hiển thị
thời gian và kết quả chu kỳ gần nhất.

Mỗi lần vị trí thực sự được cập nhật, hệ thống ghi một sự kiện vào
`data/reference-relocations.db`: camera, ô kho, Tag ID, thời gian, bốn góc cũ,
bốn góc mới và ảnh camera ngay trước khi lưu. Ảnh bằng chứng được thu nhỏ tối đa
1280 px, có viền đỏ cho vị trí cũ và viền xanh cho vị trí mới. Trong Debug, mở
**Lịch sử đặt lại vị trí** dưới từng ID để xem số lần, thời điểm và ảnh; dữ liệu
được phân trang, ảnh chỉ tải khi cần. Bản ghi và ảnh quá 7 ngày tự động bị xóa.
Chu kỳ không đổi, không thấy mã, trùng ID hoặc quét lỗi không tạo lịch sử.

### Lịch sử Trống/Có hàng của từng ô

Trang **Quản lý kho** có mục **Lịch sử từng ô kho**. Chọn một ô để xem thời
điểm FSM đã xác nhận ô chuyển sang `EMPTY` (Trống) hoặc `OCCUPIED` (Có hàng),
camera cung cấp bằng chứng và ảnh toàn cảnh tại đúng thời điểm chuyển trạng thái.
Ảnh được thu theo tỷ lệ xuống tối đa 1280 px để tiết kiệm dung lượng nhưng không
làm thay đổi frame mà detector đang xử lý.
Frame trung gian, trạng thái chờ, `UNKNOWN`, lỗi camera và lệch hình học không
được ghi thành lịch sử hàng hóa, nhờ đó không làm sai nghĩa “có hàng”. Ảnh chỉ
được trình duyệt tải khi cần và lịch sử tự cập nhật khi trạng thái ô đang chọn
thay đổi, không cần F5.
Khi server khởi động lại hoặc cấu hình được nạp lại, FSM đối chiếu trạng thái mới
với sự kiện cuối đã lưu nên không tạo bản ghi trùng nếu trạng thái vật lý vẫn giữ nguyên.

Dữ liệu nằm trong `data/warehouse-slot-history.db`. Hệ thống tự xóa mọi bản ghi
quá 7 ngày; nếu tổng dữ liệu lịch sử đạt 1 GB thì tiếp tục xóa sự kiện cũ nhất
cho đến khi xuống dưới giới hạn. Việc dọn dẹp chạy khi khởi động, khi ghi/đọc
lịch sử và trong chu kỳ bảo trì. Lỗi lưu lịch sử chỉ được ghi log, không được
làm dừng detector, FSM hoặc MQTT.

```toml
[webui]
reference_rescan_interval_s = 300.0
reference_rescan_confirmation_samples = 3
```

Đặt `reference_rescan_interval_s = 0` để tắt. Không nên giảm dưới
60 giây trên hệ nhiều camera vì full detector tạo một nhịp CPU ngắn.

Benchmark tổng hợp 1920×1080, cùng một ROI và 200 vòng trên máy phát triển cho
kết quả tham khảo: detector chuẩn khoảng 4,4 ms/frame, matcher gồm crop ROI +
chuyển grayscale khoảng 0,66 ms/frame (nhanh hơn khoảng 6,7 lần, visibility
100%). Chạy lại trên máy triển
khai bằng:

```powershell
& .\.venv\Scripts\python.exe .\scripts\benchmark_partial_matcher.py --iterations 200
```

### Tối ưu tự động

`performance_mode = "auto"` giữ capture/preview ở chất lượng camera và chỉ điều
chỉnh workload detector. Bộ điều khiển dựa trên tải pixel × diện tích ROI × FPS,
latency thực đo, hysteresis và cạnh tag nhỏ nhất.

Trên WebUI, chức năng này mang tên **Tự động tối ưu hiệu năng**. Nó không quét
ROI và không quyết định cách commissioning mã; tắt nó chỉ mở các thông số độ
phân giải, FPS, luồng CPU và mức giảm tải để kỹ sư đặt tay.

- `detector_max_width`: giới hạn chiều rộng ảnh đưa vào detector, không giảm độ
  phân giải video nguồn/preview.
- `minimum_working_tag_edge_px`: ngăn tự giảm ảnh đến mức tag quá nhỏ.
- `quad_decimate`: `1.0`, `1.5`, `2.0`, `3.0`, `4.0`.
- Auto mode dành khoảng 25% logical CPU cho OS, FFmpeg và WebUI; tối đa 32 thread
  detector toàn máy và mặc định tối đa 4 thread/camera.
- `performance_mode = "manual"` dùng đúng `threads` và `quad_decimate` đã đặt.

Frozen detection mặc định tắt vì cảnh kho tĩnh là bình thường. Chỉ bật sau khi
đã đo hình ảnh thật và chọn ngưỡng phù hợp.

## Thiết lập kho và AprilTag

Mặc định hệ thống dùng `tagStandard41h12`. Một kho dùng một family; khi lưu kho,
WebUI áp family đó cho mọi camera. ID được xếp từ trái sang phải rồi từ trên
xuống dưới, phải duy nhất và nằm trong phạm vi family.

| Family | Số ID | Phạm vi ID |
| --- | ---: | ---: |
| `tag16h5` | 30 | 0–29 |
| `tag25h9` | 35 | 0–34 |
| `tag36h11` | 587 | 0–586 |
| `tagCircle21h7` | 38 | 0–37 |
| `tagCircle49h12` | 65.535 | 0–65.534 |
| `tagCustom48h12` | 42.211 | 0–42.210 |
| `tagStandard41h12` | 2.115 | 0–2.114 |
| `tagStandard52h13` | 48.714 | 0–48.713 |

WebUI giới hạn số ô chỉnh sửa ở `min(số ID family, 1000)` để trình duyệt vẫn
ổn định. Ảnh mẫu đi kèm lấy từ
[AprilRobotics/apriltag-imgs](https://github.com/AprilRobotics/apriltag-imgs),
giấy phép BSD-2-Clause.

Hai schema cấu hình kho:

- Schema v1: grid legacy, chưa có dữ liệu gán camera đáng tin cậy. Khi chuyển
  sang schema v2, các vị trí bắt đầu ở trạng thái chưa gán thay vì tự gán mọi camera.
- Schema v2: `[[slots]]` và `[[slots.views]]` mô tả rõ quan hệ
  slot–camera–ROI. Registry kiểm tra trùng slot ID, vị trí, tag ID và camera view.

## WebUI và phân quyền

| Trang | Quyền truy cập | Chức năng |
| --- | --- | --- |
| `/history` | Khách, không cần đăng nhập | Tra cứu lịch sử Trống/Có hàng đã xác nhận theo từng ô. |
| `#/overview` | Vận hành, Quản trị | Tổng quan trạng thái kho, carousel/lưới camera và chế độ rộng. |
| `#/cameras` | Quản trị | Danh sách, trạng thái và cấu hình camera/ROI. |
| `#/camera/<id>` | Quản trị | RTSP, ROI, overlay, debug pixel/margin/Hamming/backend. |
| `#/warehouse` | Vận hành, Quản trị | Vận hành xem trạng thái/lịch sử; Quản trị được sửa ma trận và ID. |
| `#/integration` | Quản trị | Thiết lập MQTT. |

Trang khách `/history` là một entrypoint và API riêng, không phải bản SPA quản
trị được che nút bằng CSS. Backend chỉ trả tên kho, danh sách ô, thời điểm,
trạng thái trước/sau và lý do xác nhận đã khái quát hóa. Trang này không tải
trạng thái trực tiếp, luồng camera, Tag ID, camera ID, thông số detector, dung
lượng lưu trữ, cấu hình MQTT hoặc ảnh hiện trường. Nếu một sự kiện có ảnh bằng
chứng, khách chỉ thấy thông báo cần đăng nhập để xem ảnh.
Tên kho, mã ô, trạng thái và thời điểm thay đổi chính xác là dữ liệu công khai
theo thiết kế này; chỉ bật cổng HTTP cho mạng/người dùng đã được phép xem các
thông tin vận hành đó.

WebUI có tiếng Việt/Anh; theme và chế độ xem camera lưu trong browser.
Mọi thao tác cần xác nhận dùng modal AUBOT ở giữa màn hình, hỗ trợ
phím `Esc` và mặc định focus vào **Hủy** để tránh thao tác nhầm.

Hai lựa chọn **Vẽ khung mã đang nhận diện** và **Bật Debug AprilTag** được lưu
trong `config/monitoring.toml` theo từng camera (`draw_detections` và
`debug_enabled`). Chúng không còn phụ thuộc `localStorage`, vì vậy máy tính hoặc
điện thoại khác đăng nhập sẽ nhận cùng thiết lập. Thay đổi hai trường hiển thị
này không restart capture/detector và không tác động camera khác.

Khi xóa camera, WebUI gửi cùng một giao dịch gồm danh sách camera mới
và danh sách slot đã gỡ các `views` thuộc camera bị xóa. Slot, Tag ID
và ROI của những camera khác được giữ nguyên; registry không bao giờ
nhận cấu hình có view tham chiếu một camera không còn tồn tại.

### Các mức truy cập

- Khách (`guest`): chỉ xem `/history` và contract lịch sử công khai tối thiểu.
- Vận hành (`operator`): đăng nhập bằng `APRILTAG_WEBUI_TOKEN`, được xem trạng
  thái, video và lịch sử đầy đủ nhưng hoàn toàn không được ghi cấu hình.
- Quản trị (`admin`): đăng nhập trực tiếp bằng `APRILTAG_CAMERA_ADMIN_TOKEN` để
  nhận đồng thời phiên vận hành và quản trị, hoặc nâng quyền từ phiên vận hành
  qua `/api/auth/camera/login`. Mọi `POST /api/config`, kể cả cấu hình kho, đều
  yêu cầu quyền này. Hai biến môi trường đều bắt buộc và phải khác nhau; server
  từ chối khởi động nếu thiếu mã quản trị hoặc hai vai trò dùng chung một mã.

`GET /api/v1/me` là endpoint công khai an toàn để WebUI biết vai trò hiện tại;
response chỉ có `authenticated`, `role` và danh sách `capabilities`, không chứa
token hay ID phiên. `POST /api/auth/admin/lock` chỉ khóa quyền quản trị và giữ
phiên vận hành. `POST /api/auth/logout` vô hiệu hóa và xóa cả hai cookie.

Phiên Vận hành mặc định hết hạn sau 1.800 giây không hoạt động, tối thiểu 60
giây và được gia hạn khi dashboard còn trao đổi dữ liệu. Danh sách phiên Vận
hành được ghi nguyên tử vào `data/webui_operator_sessions.json`, vì vậy restart
WebUI không buộc các dashboard đang hoạt động đăng nhập lại. File chỉ chứa ID
phiên ngẫu nhiên và thời điểm hết hạn, không chứa mã đăng nhập. Quyền Quản trị
chỉ nằm trong RAM và có hạn tuyệt đối bằng `--session-seconds` (mặc định 30 phút),
không được SSE/status tự gia hạn; sau đó WebUI tự hạ về Vận hành trong tối đa 30
giây. Có thể dùng **Khóa quyền quản trị** sớm hơn khi rời máy. Cookie phiên không
đặt hạn cố định phía browser, dùng `HttpOnly`, `SameSite=Strict`; login giới hạn 5 lần sai/IP
trong 5 phút. Server tích hợp là HTTP, không có TLS và cookie không thể đặt
`Secure`; không mở trực tiếp ra Internet. Qua mạng không tin cậy phải đặt sau
VPN, SSH tunnel hoặc HTTPS reverse proxy.

`config/monitoring.toml` có thể chứa mật khẩu RTSP/MQTT nên không commit hoặc gửi
công khai. API chỉ trả nguồn camera cho camera-admin; log redaction credential.

## Cấu hình

File thật: `config/monitoring.toml`; schema đầy đủ tham khảo tại
`config/monitoring.example.toml`.

Mỗi lần WebUI lưu cấu hình, server ghi file tạm trong cùng thư mục, `flush` và
`fsync` dữ liệu, thay file chính bằng thao tác atomic rồi `fsync` thư mục trên
Linux. Server giữ `monitoring.toml.last-known-good` và tối đa năm bản
`monitoring.toml.backup.1` … `.backup.5`; tất cả dùng quyền `600` trên Ubuntu và
được Git ignore. Khi khởi động, nếu file chính hỏng hoặc bị mất, server phục hồi
theo thứ tự `last-known-good` rồi backup mới nhất. File hỏng gần nhất được giữ ở
`monitoring.toml.corrupt` để chẩn đoán. Nếu không còn bản hợp lệ, server dừng với
lỗi rõ ràng thay vì chạy kho rỗng và phát dữ liệu sai.

```toml
schema_version = 1

[webui]
bind = "127.0.0.1"
port = 8080
camera_stale_after_s = 5.0
camera_startup_grace_s = 10.0
camera_processing_stale_after_s = 3.0
camera_read_timeout_s = 5.0
camera_frozen_after_s = 0.0

[warehouse]
name = "Kho chinh"
family = "tagStandard41h12"
rows = 4
columns = 6
start_tag_id = 1

[[cameras]]
id = "gate-a"
label = "Cong A"
zone = "Nhap hang"
source = "rtsp://user:password@camera-ip:554/stream1"
resolution_mode = "auto"
width = 3840
height = 2160
fps = 15
enabled = true
family = "tagStandard41h12"
performance_mode = "auto"
detector_max_width = 1280
minimum_working_tag_edge_px = 14.0
minimum_decision_margin = 35.0
roi_x = 0.0
roi_y = 0.0
roi_width = 1.0
roi_height = 1.0
```

Các trạng thái camera có thể xuất hiện: `disabled`, `starting`, `online`,
`error`, `reconnecting`, `stale`, `processing_stale`, `frozen`, `stopped`.

Hai trạng thái slot dễ nhầm khi commissioning:

- `PENDING_VERIFICATION` / **Chờ xác nhận mã**: ROI tham chiếu thủ công đã
  lưu nhưng chưa được camera nhìn thấy đúng mã thật và hình học sạch.
  View này chưa được phép bỏ phiếu `EMPTY` hay `OCCUPIED`.
- `UNKNOWN` / **Chưa xác định**: chưa có bằng chứng hợp lệ, ví dụ
  slot chưa gán camera, camera duy nhất đang tắt, hoặc runtime chưa có
  quan sát đầu tiên. Cả hai trạng thái đều không được mã hóa thành
  `OCCUPIED`.

## MQTT contract cho FMS

MQTT là đầu ra chính thức, một chiều; chương trình không nhận lệnh điều khiển từ
broker. Chương trình kiểm tra thay đổi theo `interval_s`; `status/json` và
`status/bits` được gửi đồng thời khi trạng thái thay đổi hoặc đến chu kỳ
`heartbeat_s` (mặc định 10 giây). `alerts/json` chỉ gửi theo sự kiện:

```text
warehouse/vision/{company_id}/{site_id}/{warehouse_id}/status/json
warehouse/vision/{company_id}/{site_id}/{warehouse_id}/status/bits
warehouse/vision/{company_id}/{site_id}/{warehouse_id}/alerts/json
```

Ví dụ:

```text
warehouse/vision/aubot/ha-noi/kho-vp/status/json
warehouse/vision/aubot/ha-noi/kho-vp/status/bits
warehouse/vision/aubot/ha-noi/kho-vp/alerts/json
```

Subscribe mọi trạng thái kho hoặc mọi cảnh báo:

```text
warehouse/vision/+/+/+/status/+
warehouse/vision/+/+/+/alerts/json
```

`company_id`, `site_id`, `warehouse_id` chỉ dùng chữ thường, số, `_`, `-`, tối
đa 64 ký tự. `warehouse_id` là định danh tích hợp ổn định, khác tên hiển thị kho.
Hỗ trợ MQTT 3.1.1, TLS, QoS 0/1, retain, username/password và client ID. Mật khẩu
là write-only; API chỉ trả `password_set`.

Payload JSON `WAREHOUSE_STATUS_V1`:

```json
{
  "schema": "WAREHOUSE_STATUS_V1",
  "source_type": "vision",
  "company_id": "aubot",
  "site_id": "ha-noi",
  "warehouse_id": "kho-vp",
  "warehouse_name": "Kho VP",
  "slot_count": 4,
  "order": "left_to_right_top_to_bottom",
  "state_bits": "00011011",
  "states": ["EMPTY", "OCCUPIED", "UNKNOWN", "FAULT"],
  "diagnostic_states": ["EMPTY", "OCCUPIED", "UNKNOWN", "FAULT"],
  "occupied_count": 1,
  "empty_count": 1,
  "unknown_count": 1,
  "fault_count": 1,
  "misaligned_count": 0,
  "sequence": 125,
  "layout_version": "87b865b9cd93",
  "generated_at": "2026-08-12T10:20:30Z"
}
```

Mỗi ô chiếm đúng 2 bit theo thứ tự row-major:

| Bit | Trạng thái |
| --- | --- |
| `00` | `EMPTY` |
| `01` | `OCCUPIED` |
| `10` | `UNKNOWN` |
| `11` | `FAULT` |

Topic `/bits` chỉ chứa chuỗi `state_bits`, không separator/newline, độ dài bằng
`slot_count × 2`. Không dùng contract `occupied_bits`/`valid_bits` cũ vì dễ hiểu
nhầm `UNKNOWN` hoặc `FAULT` thành ô trống. Khuyến nghị QoS 1 và retain bật.

Topic `/alerts/json` dùng contract `WAREHOUSE_ALERTS_V1`, chứa cảnh báo
`CAMERA_UNAVAILABLE`, `SLOT_GEOMETRY_SUSPECT`, `SLOT_MISALIGNED` và
`SLOT_COMMISSIONING_PENDING` cùng `camera_id`, `slot_id`, vị trí tuần tự, Tag ID
và nguyên nhân. Topic này chỉ gửi một lần khi khởi động, khi cảnh báo xuất hiện,
thay đổi hoặc được khắc phục; thay đổi timestamp và số đo nhỏ giữa các frame
không làm gửi lại. Khi hết cảnh báo, publisher gửi đúng một payload
`overall_status = "OK"`, `alerts = []` và `resolved_alerts` chỉ rõ camera/ô/Tag
ID vừa phục hồi. Nên bật retain để broker giữ trạng thái cảnh báo mới nhất.
`diagnostic_states` có thể
ghi `MISALIGNED`; `states/state_bits` vẫn giữ bốn trạng thái occupancy tương
thích FMS hiện có.

## API WebUI

Hai endpoint đọc tối thiểu sau phục vụ trang khách và không cần session:

- `GET /api/public/v1/history-index` — tên kho và danh sách ô đang bật.
- `GET /api/public/v1/slots/{id}/history?limit=20&offset=0` — lịch sử trạng thái
  đã xác nhận đã loại bỏ camera, Tag ID, chẩn đoán và ảnh hiện trường.

Các endpoint còn lại phục vụ WebUI quản trị và đều cần session WebUI trừ login.
Đây không phải public contract cho FMS; FMS phải dùng MQTT.

`GET /api/config` trả theo vai trò: Vận hành chỉ nhận nhãn camera, kích thước
hiển thị, ma trận kho và gán camera–ô; RTSP, MQTT, ROI, bit tham chiếu và tham số
detector chỉ có trong response Quản trị. `/api/v1/metrics`, cấu hình MQTT,
debug camera và lịch sử dời tham chiếu cũng yêu cầu quyền Quản trị.

GET:

- `/api/config`
- `/api/integration` — cần camera-admin
- `/api/auth/camera/status`
- `/api/status`
- `/api/v1/cameras/health`
- `/api/v1/metrics`
- `/api/v1/slots` và `/api/v1/slots/{id}`
- `/api/v1/slots/{id}/history?state=EMPTY|OCCUPIED&limit=20&offset=0` — lịch sử
  trạng thái đã xác nhận của một ô
- `/api/slot-history/{event_id}/image.jpg` — ảnh bằng chứng của lần đổi trạng thái
- `/api/cameras/{id}/stream.mjpg`
- `/api/cameras/{id}/snapshot.jpg`
- `/api/cameras/{id}/debug` — cần camera-admin
- `/api/cameras/{id}/reference-history?slot_id=...&tag_id=...` — lịch sử 7 ngày,
  cần camera-admin
- `/api/reference-relocations/{event_id}/image.jpg` — ảnh bằng chứng đã xác thực

POST:

- `/api/auth/login`, `/api/auth/camera/login`, `/api/auth/logout`
- `/api/config`
- `/api/integration` — cần camera-admin
- `/api/cameras/{id}/scan` — cần camera-admin
- `/api/cameras/{id}/manual-reference` — tạo tham chiếu chờ xác nhận
  từ ROI bốn góc, cần camera-admin

HTTP áp `no-store`, `nosniff`, `X-Frame-Options: DENY`; JSON request tối đa 1 MB.

## Phiên bản và dependency production

`pyproject.toml` là khai báo dependency tương thích dành cho phát triển. Máy
production phải cài từ [`requirements-production.lock`](requirements-production.lock)
để dùng đúng bộ phiên bản đã kiểm chứng trên Ubuntu, sau đó cài project bằng
`pip install --no-deps .`. Không dùng `pip install -e` cho release cố định.

Khi chủ động nâng một dependency, sửa pin trong lock, tạo môi trường sạch, chạy
toàn bộ test trên Python 3.9–3.12 và kiểm chứng camera thật trên Ubuntu trước khi
commit. Không tự nâng dependency trực tiếp trên máy production đang vận hành.

## Kiểm thử và đóng gói

### Kiểm thử phần mềm

```powershell
& .\.venv\Scripts\python.exe -m pytest -q
& .\.venv\Scripts\python.exe -m ruff check .
& .\.venv\Scripts\python.exe -m compileall src
& .\.venv\Scripts\python.exe -c "import tunglam_apriltag.webui"
```

Sau khi sửa JavaScript:

```powershell
Get-ChildItem src\tunglam_apriltag\web_assets\*.js | ForEach-Object {
  node --check $_.FullName
}
```

### Soak test

Server phải đang chạy:

```powershell
& .\.venv\Scripts\python.exe scripts\soak_test.py `
  --url http://127.0.0.1:8080/api/status `
  --token "<mat-khau-webui>" `
  --duration-hours 8 `
  --interval-s 30 `
  --output logs\soak.jsonl
```

Test thật phải dùng đúng camera, độ phân giải và topology mạng production.

### Build detector C++

Ubuntu production tự build extension khi chạy `pip install --no-deps .`. Có thể build
và xác nhận lại riêng bằng:

```bash
bash scripts/build_native_detector.sh
./.venv/bin/python -c "from tunglam_apriltag.detection.apriltag_detector import AprilTagDetector; print(AprilTagDetector().backend)"
```

Kết quả mong đợi là `cpp`. Ubuntu cần `build-essential`, `python3-dev` và
`libdl` của hệ thống; `libapriltag.so` được lấy đúng phiên bản từ wheel
`pupil-apriltags` đang cài trong venv.

Benchmark tham khảo trên server Ubuntu, ảnh tổng hợp 1280×720 chứa một
`tag36h11`, 40 vòng sau warm-up: C++ trung bình 10,21 ms (p95 16,01 ms), còn
backend ctypes trung bình 12,14 ms (p95 20,86 ms). Kết quả phụ thuộc CPU/ảnh;
lợi ích chính khi chạy nhiều camera là bridge C++ giải phóng GIL trong lúc lõi
AprilTag xử lý.

Trên Windows:

```powershell
.\scripts\build_native_detector.ps1
```

Script cần Zig (mặc định `.tools\zig-0.16.0\zig.exe`) hoặc truyền `-Zig`.

### Đóng gói portable không ZIP

```powershell
& .\.venv\Scripts\python.exe -m pip install -e ".[build]"
.\scripts\build_portable.ps1 -NoZip
```

Thư mục kết quả:

```text
dist\TungLamAprilTag-windows-x64-YYYYMMDD-HHMMSS
```

Đưa cả cấu hình local (có thể chứa credential) vào bản chuyển máy:

```powershell
.\scripts\build_portable.ps1 -IncludeLocalConfig -NoZip
```

Tùy chọn `-IncludeTagLibrary` thêm toàn bộ ảnh tag để in (hơn 159.000 file);
`-FfmpegPath` chỉ định FFmpeg. Không cần thư viện ảnh đầy đủ để WebUI vận hành.

## Xử lý sự cố

### `APRILTAG_WEBUI_TOKEN must not be empty`

Đặt biến trong đúng PowerShell đang chạy server. Trong CMD dùng `set`, không dùng
cú pháp `$env:` của PowerShell.

### Port 8080 bị chiếm hoặc có hai server

```powershell
Get-NetTCPConnection -LocalPort 8080 -State Listen |
  Select-Object LocalAddress,LocalPort,OwningProcess
Get-Process -Id <PID>
```

### Điện thoại không vào được

Kiểm tra server bind `0.0.0.0`, lấy `IPv4 Address` bằng `ipconfig`, dùng đúng
`http://IP-PC:8080`, kiểm tra cùng mạng/route và Windows Firewall.

### Ping camera được nhưng RTSP không mở

```powershell
Test-NetConnection <IP-camera> -Port 554
ffplay -rtsp_transport tcp "rtsp://user:password@IP:554/path"
```

Ping chỉ chứng minh ICMP; không chứng minh RTSP, credential, codec hoặc path đúng.

### Auto resolution không mở camera

```powershell
ffmpeg -version
ffprobe -version
```

Với camera qua VPN/WireGuard chậm, tăng `camera_read_timeout_s` sau khi đo thời
gian probe thực tế.

### FPS thấp hoặc Python dùng CPU cao

Xem `/api/v1/metrics` hoặc debug camera: `capture_fps`, `processing_fps`,
`detector_latency_ms`, `skipped_frames`, `decode_backend`, detector resolution và
cạnh tag. Ưu tiên auto mode, ROI chính xác và hardware decode. Không giảm ảnh đến
mức cạnh tag dưới `minimum_working_tag_edge_px`.

Nếu nhận diện vẫn đạt 15 FPS nhưng hình WebUI giật, đo riêng nhịp multipart MJPEG
và kiểm tra profile đang chọn. `Chất lượng cao` phải tiến gần 15 FPS; `Mượt`
được giới hạn 10 FPS. Với camera qua WireGuard/VPN, đo thêm ping jitter: không mất
gói nhưng độ trễ dao động hàng trăm mili giây vẫn gây khựng cho một camera riêng.

### Không thấy cột GPU tăng

AprilTag vẫn chạy CPU; GPU chỉ có thể decode video. Kiểm tra `decode_backend`,
không suy luận chỉ từ Task Manager khi tải decode nhỏ.

### Video đứng nhưng camera vẫn online

Frozen detection mặc định tắt. Chỉ bật sau khi thu mẫu cảnh kho tĩnh để tránh
báo giả.

### MQTT không gửi

Kiểm tra `enabled`, broker/port/TLS/auth, ba ID topic, firewall và thông báo lỗi
trong trang MQTT. Subscribe trực tiếp topic `/json` và `/bits` để đối chiếu.

### Portable vẫn hiện giao diện cũ

Build lại và sao chép đúng thư mục có timestamp mới; dừng process EXE cũ trước
khi thay folder.

## Cấu trúc mã nguồn

```text
src/tunglam_apriltag/
├── camera/          source, worker, reconnect, health, adaptive performance
├── detection/       family catalog và detector AprilTag
├── warehouse/       registry, hợp nhất bằng chứng và FSM trạng thái kho
├── web/             application service, HTTP, security, asset loader
├── web_assets/      HTML/CSS/JavaScript của WebUI
├── diagnostics/     pose, calibration, tracking và debug độc lập
├── app.py           CLI diagnostic
├── output.py        MQTT publisher và output contract
└── webui.py         composition root/CLI WebUI

native/              extension C++ cho detector hot path
config/              cấu hình mẫu; monitoring.toml thật bị ignore
tests/               unit, integration và architecture contract
scripts/             build native, portable, soak và công cụ tài liệu
packaging/           launcher/hướng dẫn portable
docs/                kiến trúc, hardware validation và chuẩn Word
data/, logs/         dữ liệu runtime cục bộ
build/, dist/        sản phẩm build
img/apriltag-imgs/   thư viện ảnh in tùy chọn, không commit
```

Khối camera đã tách preview/JPEG, ánh xạ chẩn đoán và quét lại tham chiếu định kỳ
thành `camera/preview.py`, `camera/detection_diagnostics.py` và
`camera/reference_relocation.py`. Phần chiếu dữ liệu MQTT/FMS cũng đã chuyển
sang `web/output_projection.py` nhưng giữ nguyên các phương thức tương thích ở
`WebUiApplication`. Toán học ROI/tứ giác chuẩn hóa đã chuyển sang
`web_assets/roi-geometry.js`. Các phần lớn còn lại như API camera/kho, controller
chi tiết camera và `app.css` tiếp tục được tách theo ranh giới trách nhiệm; mỗi
checkpoint phải giữ nguyên API và chạy toàn bộ regression test.

Trên Linux, chế độ mặc định `auto` dùng một luồng BGR24 duy nhất cho cả nhận diện
và preview. Cách này tránh mở RTSP thứ hai, không chờ thêm keyframe và không làm
camera reconnect khi người vận hành mở hoặc đổi chất lượng WebUI. Nhận diện vẫn
nhận FPS gốc của camera; riêng MJPEG WebUI được giới hạn 15 FPS. GRAY8 hai luồng
chỉ còn là chế độ thử nghiệm chủ động bằng
`APRILTAG_RECOGNITION_TRANSPORT=gray8`. Số liệu và quy trình kiểm chứng nằm tại
[`docs/stage7-native-image-pipeline.md`](docs/stage7-native-image-pipeline.md).

## Checklist triển khai

- [ ] Chốt IP, subnet, gateway/VPN và tuyến từ PC đến từng camera/broker.
- [ ] Test từng RTSP bằng `ffplay` qua TCP trước khi thêm vào WebUI.
- [ ] Đồng bộ thời gian Ubuntu bằng NTP và xác nhận timezone triển khai.
- [ ] Đặt hai token mạnh, không ghi vào repo hoặc bản phát hành công khai.
- [ ] Chỉ bind LAN khi cần và giới hạn firewall của Ubuntu/reverse proxy.
- [ ] Dùng VPN/HTTPS reverse proxy nếu đi qua mạng không tin cậy.
- [ ] Chọn đúng family, in đúng ID và xác minh không trùng.
- [ ] Cấu hình grid, slot view và ROI đúng vị trí vật lý.
- [ ] Đo cạnh tag, margin và Hamming ở vị trí xa/xấu nhất.
- [ ] Thử mất mạng, reboot, sai credential, frozen stream và reconnect.
- [ ] Xác nhận FMS không hiểu `UNKNOWN`/`FAULT` là `EMPTY`.
- [ ] Đối chiếu đồng thời topic `/json` và `/bits`.
- [ ] Chạy soak với đúng độ phân giải và topology production.
- [ ] Ghi baseline CPU, RAM, FPS cho số camera mục tiêu.
- [ ] Production chạy bằng `systemd`, tự khởi động lại có kiểm soát và tài khoản
  service quyền tối thiểu; Task Scheduler/NSSM chỉ dành cho bản Windows.
- [ ] Sao lưu cấu hình và giữ một release ổn định để rollback.

Checklist phần cứng chi tiết nằm tại [docs/hardware-validation.md](docs/hardware-validation.md),
sơ đồ ranh giới module tại [docs/architecture.md](docs/architecture.md).

## Giấy phép

Mã nguồn dự án theo [MIT License](LICENSE). Ảnh AprilTag mẫu đi kèm có nguồn và
giấy phép riêng như mô tả ở phần thiết lập kho.
