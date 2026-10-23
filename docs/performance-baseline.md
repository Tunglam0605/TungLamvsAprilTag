# Ubuntu performance baseline — 0.9.0 Pilot

## Mục đích

Tài liệu này đóng băng số liệu trước các tối ưu FFmpeg và pipeline native tiếp
theo. Đây là snapshot vận hành, không thay thế soak test 24–72 giờ. Mọi thay đổi
hiệu năng phải so với cùng camera, luồng RTSP, độ phân giải, FPS và cấu hình kho.

## Mốc phần mềm

| Hạng mục | Giá trị |
| --- | --- |
| Ngày đo | 2026-08-21 |
| Git commit | `b585af1` |
| Release | `0.9.0 Pilot` |
| Nhánh | `perf/system-optimization` |
| Test | 380 passed |
| Coverage | 83% |
| Config SHA-256 | `6bec78d04028b2595d2753b0678766be3d44b6ac6d2c78c874d5ba356609ca2d` |

Không lưu nội dung cấu hình production, URL RTSP, mật khẩu hoặc MQTT credential
trong tài liệu/Git. Hash chỉ dùng để xác nhận hai lần đo có cùng cấu hình.

## Máy Ubuntu thử nghiệm

| Hạng mục | Giá trị |
| --- | --- |
| Hệ điều hành | Ubuntu 26.04 LTS, kernel 7.0.0-29-generic |
| CPU | Intel Core i5-14600K, 20 logical CPUs |
| RAM | 14 GiB, khoảng 10 GiB available lúc đo |
| Python | 3.12.14 |
| FFmpeg | 8.0.1-3ubuntu2 |
| Service | `tunglam-apriltag.service`, active/running |
| Service memory | khoảng 1.19 GiB (`MemoryCurrent`) |
| Service tasks | 296 |
| Python RSS/CPU | khoảng 472 MiB / 193% tại snapshot |
| Disk | 127 GiB, sử dụng 14% |

## Camera runtime

Số liệu lấy từ `/api/v1/metrics` sau khoảng 35 phút của phiên service hiện tại.
FPS là cửa sổ đo tức thời nên có thể dao động nhẹ quanh FPS nguồn.

| Camera | Trạng thái | Capture/Processing FPS | Bỏ frame | Reconnect | Decode | Detector | Pipeline | JPEG | Viewer |
| --- | --- | ---: | ---: | ---: | --- | --- | ---: | ---: | ---: |
| `a` | Online | 15.8 / 15.8 | 0 / 6,888 | 2 | VAAPI | partial-bit-match | 0.11 ms | 6.46 ms | 2 |
| `camera-vp` | Online | 14.4 / 14.9 | 68 / 31,954 (0.21%) | 0 | VAAPI | partial-bit-match | 5.46 ms | 6.05 ms | 1 |
| `fasd` | Online | 15.0 / 15.1 | 0 / 31,957 | 0 | VAAPI | partial-bit-match | 0.08 ms | Không encode | 0 |
| `getahgeta` | Online | 15.2 / 15.2 | 0 / 31,960 | 0 | VAAPI | partial-bit-match | 0.07 ms | Không encode | 0 |
| `b` | Disabled | 0 / 0 | 0 | 0 | — | — | — | — | 0 |

Camera `a` có hai lần reconnect trong phiên đo; tại thời điểm lấy snapshot tất
cả bốn camera bật đều online và không có lỗi MQTT hiện hành.

## FFmpeg và băng thông bộ nhớ

- Có bốn tiến trình FFmpeg cho bốn camera bật.
- Ba tiến trình chính quan sát được dùng 71 thread và khoảng 274–283 MiB RSS mỗi
  tiến trình; tiến trình còn lại vừa reconnect nên snapshot chưa ở trạng thái ổn
  định tương đương.
- Frame 2304×1296 BGR24 có kích thước 8,957,952 byte; ở 15 FPS tương đương khoảng
  128 MiB/s cho một camera qua rawvideo pipe.
- Frame 2560×1440 BGR24 có kích thước 11,059,200 byte; ở 15 FPS tương đương khoảng
  158 MiB/s.

Đây là baseline cho thử nghiệm `-threads`/`-filter_threads`; không áp dụng giới
hạn thread đồng loạt nếu chưa so sánh FPS, latency và reconnect trên một camera.

## MQTT runtime

| Hạng mục | Giá trị |
| --- | --- |
| Trạng thái | Enabled, publisher running |
| Chu kỳ kiểm tra thay đổi | 0.2 giây |
| Heartbeat | 10 giây |
| QoS / Retain | 1 / bật |
| TLS | Tắt; chỉ phù hợp LAN/VPN tin cậy |
| Published cycles | 223 |
| Published messages | 445 |
| Lỗi hiện tại | Không |

Publisher hiện đo thời điểm gửi thành công ở phía client nhưng chưa đo ACK đến
subscriber/FMS, vì vậy chưa công bố con số độ trễ MQTT đầu-cuối. Độ trễ này phải
được bổ sung ở giai đoạn observability bằng subscriber đo cùng đồng hồ NTP.

## Tiêu chí so sánh tối ưu tiếp theo

Một thay đổi chỉ được coi là tốt hơn baseline nếu:

- Camera 15 FPS giữ processing FPS trung bình tối thiểu 14 FPS.
- Tỷ lệ bỏ frame không vượt 1% trong cùng điều kiện mạng.
- Không tăng reconnect hoặc phát sinh kết luận sai `OCCUPIED` khi mất camera.
- RAM và số thread ổn định, không tăng liên tục theo thời gian.
- Việc mở/đóng preview không chặn capture, detector hoặc MQTT.
- Toàn bộ test, Ruff và kiểm tra native build đều đạt.
