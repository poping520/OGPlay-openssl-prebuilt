# OGPlay OpenSSL 静态 SDK

此仓库仅分发 OGPlay 宿主 TLS 引擎使用的可重定位静态 SDK：`libssl.a`、
`libcrypto.a` 和公共头文件。TLS 密文通过内存 BIO 处理，证书信任由消费方的
平台原生接口判定（macOS SecTrust、Android 系统 CA 目录）。本仓库不接入 OGPlay，
也不提供 CA 包、openssl.cnf、命令行程序、共享库、可加载模块或上游文档。

## 固定版本与来源

使用 [OpenSSL 3.5.9 官方 release](https://github.com/openssl/openssl/releases/tag/openssl-3.5.9)，
发布于 2026-09-29；截至 2026-11-26，它是发布已满两周的最新 3.5 LTS 补丁版。
版本选择依据为 [官方下载页](https://openssl-library.org/source/)。

- [官方 tarball](https://github.com/openssl/openssl/releases/download/openssl-3.5.9/openssl-3.5.9.tar.gz)
- 固定 SHA-256：`603f5602e2eef00d77fbd429d34dcd5822bb301757a1bc9cdb24c670f1eb859a`
- 本次 SHA-256 校验通过；本机未安装 gpg，官方 `.asc` 签名校验跳过。
  构建工具在存在 gpg 时强制校验，使用官网公钥并固定官方主密钥指纹
  `B146647E45A7B33947AB226B2A2C87D161692D40`；失败时停止。
- 源码解压在忽略的 `openssl/`，每次配置都按固定压缩包逐文件核对已有源码，
  不修改上游源码。生成文件和构建日志均位于忽略的 `.local/`。

## 平台与布局

| 平台 | Configure 目标 | 最低系统 | 头文件目录 |
| --- | --- | --- | --- |
| macOS arm64 | darwin64-arm64-cc | macOS 13.3 | include |
| macOS x64 | darwin64-x86_64-cc | macOS 13.3 | include |
| Android arm64-v8a | android-arm64 | API 23，NDK r30 | include |

三个平台共用根目录 `include/`。打包工具对上游生成的 `configuration.h` 中两处
已确认差异使用条件宏：macOS 定义 `OPENSSL_SYS_MACOSX` 且 `RC4_INT` 为
`unsigned int`；Android 不定义该平台宏且 `RC4_INT` 为 `unsigned char`。
同一个配置文件根据编译器内建目标宏选择，消费方无需额外定义宏。不修改上游源码或
构建目录；其余头文件必须逐字节一致，出现新的差异时打包失败，要求维护者审查。
三个目标都用对应编译器核对共用配置和原始生成配置的全部预处理宏逐项相等。

平台清单的 `shared_headers` 为 `include`，`shared_licenses` 为 `licenses`，
均相对于 SDK 根目录。头文件及许可证目录附带记录路径、字节数和 SHA-256 的
`manifest.json`。

## 配置与链接

三个目标均使用 `no-shared no-module no-dso no-engine no-autoload-config no-quic
no-docs no-ssl3`，保留汇编优化和默认的 `no-weak-ssl-ciphers`。provider 编入
静态库，不依赖外部模块。保留 TLS 1.0 和 TLS 1.1，最低协议和 security level
由 OGPlay 运行时控制。常规连接应由消费方设置适当策略；冒烟仅为证明旧协议存在而
对 TLS 1.0 使用 SECLEVEL=0。

`--prefix=/ogplay-openssl`、`--openssldir=/ogplay-openssl/ssl` 为中性路径。
不随附或自动加载配置文件；不要通过显式配置加载 API 或初始化选项重新启用文件加载。
C 编译使用 `-fvisibility=hidden -g0 -fPIC`。上游汇编有默认可见符号，SDK 副本另外
使用 macOS `nmedit -p` 或 NDK `llvm-objcopy --set-symbols-visibility` 隐藏所有已定义
全局符号，保留归档的跨对象链接能力。原始构建库不作此修改。

遵循上游边界：`no-quic` 关闭内置 QUIC 协议实现，仍保留第三方 QUIC TLS API 及
返回失败的兼容入口；`no-dso` 仍保留 `DSO_load` 等空后端入口。验证要求
QUIC 协议对象、ENGINE、真实 DSO 平台加载后端及动态加载函数引用均不存在，
不把这些上游入口误报成禁用失败。

消费时将仓库根目录的 `include/` 加入搜索路径，使用 `<openssl/ssl.h>` 等
公共接口。按平台 `manifest.json` 中的 `link_order` 链接：先 `lib/libssl.a`，
后 `lib/libcrypto.a`。`consumer_defines`、`system_frameworks`、`system_libraries`
和 `consumer_link_options` 均为空数组，这是两个归档整库强制链接实测的结果。
无需额外的 Apple framework 或显式 `-ldl`。

macOS 用对应 `--target=arm64-apple-macos13.3` 或
`--target=x86_64-apple-macos13.3` 的编译器。Android 用 NDK
`aarch64-linux-android23-clang++`；测试使用 `-static-libstdc++`，避免依赖设备的
libc++。C++ 驱动隐式系统依赖记录在清单 `whole_archive_link.dynamic_dependencies`：
macOS 为 libc++、libSystem；Android 为 libm、libdl、libc。OpenSSL 本身是 C 库，
C++20 是本仓库消费冒烟程序的语言要求。

## 验证与许可证

构建、暂存发布、复验与离线冒烟命令见 [工具说明](tools/README.md)。
三个包均检查架构、最低系统、调试段、全部全局定义的隐藏可见性、本机路径、关键符号、
禁用实现和整库链接。SDK 可整体移动，复验与冒烟从新位置读取清单。

OpenSSL 采用 Apache-2.0，分发时附带 [LICENSE.txt](licenses/LICENSE.txt) 及
[许可证清单](licenses/manifest.json)。Windows x64 尚未构建；增加新平台时应扩展
工具链与对象检查，不能直接复用现有平台的验证结论。

## 本次实际验证（2026-11-26）

- 三个平台的逐对象架构、最低系统、隐藏符号、无调试段、无本机路径、关键符号、
  禁用实现、整库链接均通过；共用头文件与原生配置的目标预处理宏完全一致。
- macOS arm64 原生、macOS x64 经 Rosetta、Android NX595J（API 25）均通过全部
  离线冒烟：TLS 1.3、TLS 1.2 的 AES-GCM 与 ChaCha20、SECLEVEL=0 的 TLS 1.0，
  双向读写、SNI、DER 链导出、延后信任/不信任验证、TLS 1.3 和 TLS 1.2 会话复用，
  显式初始化及后续 TLS 运行期间均没有自动打开配置文件。
- Android 旧 linker 有 `DT_FLAGS_1=0x8000001` 警告，程序退出 0，设备临时目录已清理。
- macOS arm64 同配置上游 `make test`：PASS，347 个测试配方、3,971 项断言，493 秒。
  上游因禁用配置、macOS 限制而自动跳过部分用例，包括 QUIC、动态模块/ENGINE、
  配置自动加载、共享库加载、内存泄漏 sanitizer；自定义离线冒烟和整库检查覆盖本 SDK
  消费边界。原始完整日志留在 `.local/macos-arm64-make-test.log`。
- 构建/打包工具自测通过。签名校验因缺少 gpg 跳过；Android API 23 已编译链接验证，
  实际运行设备为 API 25；Windows x64 尚未构建。
