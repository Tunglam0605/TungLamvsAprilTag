# Chuẩn trình bày tài liệu Word của dự án

Tài liệu này là baseline bắt buộc cho mọi file Microsoft Word (`.docx`) được tạo hoặc chỉnh sửa trong dự án, trừ khi người dùng chỉ định rõ một quy cách khác cho tài liệu cụ thể.

## 1. Font và văn bản thường

- Font mặc định toàn tài liệu: **Times New Roman**.
- Áp dụng cho body text, heading, bảng, caption, header, footer, mục lục và ghi chú.
- Văn bản thường dùng cỡ **12 pt**.
- Dãn dòng văn bản: **1.5 lines**.
- Không thay đổi nội dung kỹ thuật chỉ để phục vụ định dạng.
- Không tự ý đổi terminology, state name, API field, topic, path, source code identifier hoặc giá trị baseline.

## 2. Heading phân cấp

Phải dùng đúng Word paragraph styles thay vì chỉ làm chữ đậm hoặc tăng cỡ chữ thủ công:

- Cấp chương/mục chính: `Heading 1`.
- Mục con: `Heading 2`.
- Mục con cấp tiếp theo: `Heading 3`.
- Khi cần sâu hơn mới dùng `Heading 4`.

Baseline kích thước mặc định:

- `Heading 1`: Times New Roman, 14 pt, bold.
- `Heading 2`: Times New Roman, 13 pt, bold.
- `Heading 3`: Times New Roman, 12 pt, bold.
- `Heading 4`: Times New Roman, 12 pt, bold.

Heading phải phản ánh đúng cấu trúc logic của tài liệu. Nếu nội dung đã có numbering như `1.`, `1.1.`, `1.1.1.` thì giữ nguyên numbering đó và gán đúng heading level; không biến các heading thành paragraph thường.

## 3. Mục lục tự động

- Phải dùng **Table of Contents field thực của Word**.
- TOC đọc từ `Heading 1` đến tối thiểu `Heading 3`.
- Không tạo mục lục bằng các dòng text nhập tay.
- Tài liệu phải bật cơ chế update field khi mở file.
- Khi Word chưa tự refresh nội dung mục lục, người dùng có thể dùng `Ctrl+A` rồi `F9` / `Update Field`; cấu trúc field vẫn phải là automatic TOC.
- Heading `MỤC LỤC` dùng style `TOC Heading` hoặc style tương đương không bị đưa ngược vào danh sách TOC.

## 4. Đánh số trang

- Phải dùng field `PAGE`, không nhập số trang bằng text cố định.
- Page number đặt trong footer và căn giữa theo baseline dự án.
- Font footer/page number: Times New Roman.
- Khi tài liệu có section riêng với quy tắc đánh trang đặc biệt thì xử lý theo yêu cầu tài liệu đó; không hard-code số trang.

## 5. Bảng

Baseline cho toàn bộ bảng:

- Bảng đặt theo **lề trái** của vùng nội dung trang.
- Tất cả cell phải **căn giữa theo chiều dọc** (vertical center), tránh chữ dính mép trên hoặc mép dưới.
- Header row: **bold + căn giữa theo chiều ngang**.
- Nội dung body cell: **căn trái** theo mặc định.
- Các cột chỉ số/định danh ngắn như `STT`, `No.`, `#`, `ID`, `Bit` có thể căn giữa toàn cột.
- Font trong bảng: Times New Roman.
- Cỡ chữ mặc định: 12 pt, trừ khi một bảng đặc biệt được người dùng yêu cầu khác.
- Không dùng căn giữa cho mọi dữ liệu chỉ để bảng trông đều; text mô tả dài phải ưu tiên căn trái để đọc được.

## 6. Yêu cầu với tài liệu sinh từ source code

Khi tài liệu được xây dựng từ repository hoặc tài liệu kỹ thuật hiện có:

- Nội dung phải bám source hiện tại.
- Phân biệt rõ `CONFIRMED`, `REVIEW/TBD`, `NOT IMPLEMENTED` nếu tài liệu đang dùng các nhãn này.
- Không tự biến một thiết kế dự kiến thành chức năng đã implement.
- Không sửa contract/state/fail-safe semantics chỉ vì đang reformat Word.
- Tên module, class, endpoint, state, config key, path và protocol giữ đúng source.

## 7. Quy trình trước khi giao file

1. Tạo/chỉnh sửa DOCX.
2. Áp dụng standard trong file này hoặc chạy `scripts/docx_style_standard.py`.
3. Kiểm tra heading hierarchy và TOC field.
4. Kiểm tra page-number field.
5. Kiểm tra tất cả bảng: vertical center, header center, body left.
6. Render tài liệu thành từng trang để kiểm tra layout thực tế.
7. Không giao file nếu còn clipping, table overflow, mất font, heading sai level hoặc footer/page number lỗi.

## 8. Công cụ chuẩn hóa

Script dùng chung:

```powershell
python scripts/docx_style_standard.py input.docx output.docx --replace-static-toc
```

Script yêu cầu package `python-docx` và chỉ xử lý định dạng/navigation; nó không được dùng để thay đổi nội dung nghiệp vụ của tài liệu.
