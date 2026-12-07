# OGPlay OpenSSL 静态 SDK

Linux x64 SDK 位于 `linux-x64/release/lib/`（`libssl.a`、`libcrypto.a`），
与其他平台共用 `include/` 和 `licenses/`。使用上游 `linux-x86_64` 目标，
使用系统 Clang/Clang++，保留汇编优化；消费时按 ssl、crypto 顺序链接，并使用 `-pthread`。
Linux 构建、验证命令及 glibc 要求见 [工具说明](tools/README.md#linux-x64)。

此仓库仅分发 OGPlay 宿主 TLS 引擎使用的可重定位静态 SDK：`libssl.a`、
`libcrypto.a`（Windows 为 `libssl.lib`、`libcrypto.lib`）和公共头文件。TLS 密文通过内存 BIO 处理，证书信任由消费方的
平台原生接口判定（macOS SecTrust、Android 系统 CA 目录、Windows 原生证书链接口）。本仓库不接入 OGPlay，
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

| 平台 | Configure 目标 / 工具链 | 最低系统 | 头文件目录 | 验证状态 |
| --- | --- | --- | --- | --- |
| iOS arm64 | ios64-xcrun；Xcode 26.3 / iPhoneOS 26.2，Apple clang 17 | iOS 14.0 | include | 仅链接验证，未在设备运行 |
| macOS arm64 | darwin64-arm64-cc | macOS 13.3 | include | 既有验证见下文 |
| macOS x64 | darwin64-x86_64-cc | macOS 13.3 | include | 既有验证见下文 |
| Android arm64-v8a | android-arm64 | API 23，NDK r30 | include | 既有验证见下文 |
| Windows x64 | VC-WIN64A | 未单独验收最低 Windows 版本 | include | 既有验证见下文 |
| Linux x64 | linux-x86_64 | glibc，版本要求见 Linux 平台清单 | include | 既有验证见下文 |

六个平台共用根目录 `include/` 和 `licenses/`，平台清单的 `shared_headers` 为
`include`、`shared_licenses` 为 `licenses`，均相对于 SDK 根目录。Windows release
不再保留自有 include。头文件与许可证清单记录逐文件大小和 SHA-256。

`configuration.h` 根据编译器内建目标宏选择：macOS 的 `OPENSSL_SYS_MACOSX`、Windows
x64 的 `OPENSSL_SYS_WIN64A`；macOS/Android/Linux 使用 LP64 的 `SIXTY_FOUR_BIT_LONG`，
Windows 使用 LLP64 的 `SIXTY_FOUR_BIT`；仅非 Windows 定义 `OPENSSL_NO_WINSTORE`；
Android 的 `RC4_INT` 为 `unsigned char`，其余目标为 `unsigned int`。
消费方无需手动定义平台配置。准入仅接受上述六种目标，Windows ARM64/ARM64EC/x86 均拒绝。

打包只修改 SDK 头文件副本；Windows 生成文件的 CRLF 和已知生成器注释归一化为与
共用文件一致的 LF 与注释，非生成头文件必须逐字节相同。其余差异拒绝打包。
合并配置须通过目标预处理宏等价检查；本次合并的验证范围见文末。

## 配置与链接

五个目标均使用 `no-shared no-module no-dso no-engine no-autoload-config no-quic
no-docs no-ssl3`，保留汇编优化和默认的 `no-weak-ssl-ciphers`。provider 编入
静态库，不依赖外部模块。保留 TLS 1.0 和 TLS 1.1，最低协议和 security level
由 OGPlay 运行时控制。常规连接应由消费方设置适当策略；冒烟仅为证明旧协议存在而
对 TLS 1.0 使用 SECLEVEL=0。

macOS/Android/Linux 的 `--prefix=/ogplay-openssl`、`--openssldir=/ogplay-openssl/ssl` 为中性路径。
不随附或自动加载配置文件；不要通过显式配置加载 API 或初始化选项重新启用文件加载。
macOS/Android/Linux 的 C 编译使用 `-fvisibility=hidden -g0 -fPIC`。上游汇编有默认可见符号，SDK 副本另外
使用 macOS `nmedit -p` 或 NDK `llvm-objcopy --set-symbols-visibility` 隐藏所有已定义
全局符号，保留归档的跨对象链接能力。原始构建库不作此修改。

遵循上游边界：`no-quic` 关闭内置 QUIC 协议实现，仍保留第三方 QUIC TLS API 及
返回失败的兼容入口；`no-dso` 仍保留 `DSO_load` 等空后端入口。验证要求
QUIC 协议对象、ENGINE 和真实 DSO 平台加载后端均不存在；macOS/Android 还要求无
动态加载函数引用，Windows 则逐对象区分系统兼容探测（见下文）。不把这些上游入口
误报成禁用失败。

消费时将仓库根目录的 `include/` 加入搜索路径，使用 `<openssl/ssl.h>` 等
公共接口。macOS/Android 按平台 `manifest.json` 中的 `link_order` 链接：先 `lib/libssl.a`，
后 `lib/libcrypto.a`。`consumer_defines`、`system_frameworks`、`system_libraries`
和 `consumer_link_options` 均为空数组，这是两个归档整库强制链接实测的结果。
无需额外的 Apple framework 或显式 `-ldl`。

macOS 用对应 `--target=arm64-apple-macos13.3` 或
`--target=x86_64-apple-macos13.3` 的编译器。Android 用 NDK
`aarch64-linux-android23-clang++`；测试使用 `-static-libstdc++`，避免依赖设备的
libc++。C++ 驱动隐式系统依赖记录在清单 `whole_archive_link.dynamic_dependencies`：
macOS 为 libc++、libSystem；Android 为 libm、libdl、libc。OpenSSL 本身是 C 库，
C++20 是本仓库消费冒烟程序的语言要求。Windows 消费参数及系统库见下节。

## 验证与许可证

构建、暂存发布、复验与离线冒烟命令见 [工具说明](tools/README.md)。
三个包均检查架构、最低系统、调试段、全部全局定义的隐藏可见性、本机路径、关键符号、
禁用实现和整库链接。SDK 可整体移动，复验与冒烟从新位置读取清单。

OpenSSL 采用 Apache-2.0，分发时附带 [LICENSE.txt](licenses/LICENSE.txt) 及
[许可证清单](licenses/manifest.json)。Windows x64 已增加独立 COFF、CRT 与消费验证，结果见下文。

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
  实际运行设备为 API 25。Windows 的独立结果见下文。

## Windows x64

原生构建使用 VS 2026，由 `vswhere -latest` 选择 C++ x64 工具并加载 `vcvars64.bat`。
本次为 VS 18.8.12023.21、MSVC 工具集 14.51.36231（cl 19.51.36252）、
Windows SDK 10.0.28000.0、Strawberry Perl 5.42.3.1 发行版（Perl 5.42.3，
MSWin32-x64-multi-thread）、NASM 3.01、LLVM/clang-cl 23.1.5、nmake 14.51.36252.0。
LLVM 从 `SKIA_LLVM` 或 `--llvm` 选择，Perl 可用 `--perl` 指定；不使用 Git/MSYS Perl。

Configure 的完整参数为：

```text
VC-WIN64A no-shared no-module no-dso no-engine no-autoload-config no-quic no-docs no-ssl3
CFLAGS=/O2 /MD /W3 /wd4090 /nologo /experimental:deterministic /pathmap:<SOURCE>=openssl
ASFLAGS=
LDFLAGS=/nologo /opt:ref
```

未修改上游源码，也未使用自定义目标。`CFLAGS` 是一个完整的 Configure 变量参数。
上游静态库默认 `/Zi /Fdossl_static.pdb /MT /Zl`，项目级 CFLAGS 最后展开，故 `/MD`
覆盖 `/MT`；cl 的 D9025 提示对此覆盖属于预期。实际 LIB_CFLAGS 已编译确认 `_DLL`
定义且 `_DEBUG` 未定义。保留 `/Zl`，逐对象允许无默认库或动态 release CRT，禁止
LIBCMT/LIBUCRT、调试 CRT 和 `/EXPORT:`。消费方使用 `/MD /EHsc /std:c++20`，
无需 `/NODEFAULTLIB`。`ASFLAGS=` 去除 NASM 默认 `-g`，汇编优化仍保留。
SDK 副本再用 `llvm-objcopy --strip-debug` 去除 CodeView；原始构建库保持不变。
`/experimental:deterministic` 配合 `/pathmap` 将 MSVC 内联头文件 `__FILE__` 中的
本机源码路径映射为 `openssl`。实际 Configure 使用本机源码绝对路径，清单用 `<SOURCE>`
占位。OpenSSL 会将完整编译选项写入 `compiler_flags` 诊断字符串，因此 SDK 副本另外
只对 info/cversion 对象内的该字符串作等长中性化：路径改为 `<SOURCE>`，已剥离的
`/Zi /Fd...pdb` 选项置空；归档索引、指令、重定位与原始构建产物均不改。

清单 `consumer_link_options` 必须保留 `/OPT:NOICF`。本机实测，去调试 SDK 在 MSVC
默认 ICF 下 RSA 生成失败，关闭 ICF 后 cl 与 clang-cl 全部离线用例通过；原始构建库在
相同链接优化下未复现。此处只记录实测消费约束，不将差异推断为某个工具的已知缺陷。
[Microsoft 的 ICF 说明](https://learn.microsoft.com/cpp/build/reference/opt-optimizations)
指出该优化可能合并函数或只读数据的地址，依赖独立地址的程序应关闭它。

Windows 不设置 `--prefix` 或 `--openssldir`，保留上游默认
`C:\Program Files\Common Files\SSL`。该目录需要管理员权限，避免普通用户可创建的
OPENSSLDIR 被植入配置或证书的风险（CVE-2019-1552）。不分发 CA 或配置。
**消费方不得调用 `X509_STORE_set_default_paths`、`SSL_CTX_set_default_verify_paths`
或配置加载 API**，也不得重新启用自动配置加载。证书信任由平台原生接口判定，Windows
使用 `CertGetCertificateChain` / `CertVerifyCertificateChainPolicy`。
真实 DSO 后端不含实现或引用；上游仍生成 dso_dl/dlfcn/win32/vms 空对象，仅含编译器
标记。`cryptlib` 为 `_OPENSSL_isservice` 检测引用 GetProcAddress，`bio_addr` 因 Windows SDK
wspiapi.h 的系统目录 Winsock 兼容探测引用 LoadLibraryA/GetProcAddress，逐对象列入
manifest；这些引用不属于 DSO 后端。第三方 QUIC TLS API、quic_vlint 工具对象与 DSO
空后端兼容入口原样保留，实际符号及对象清单见 manifest 的 verification。

`winstore` 及其余 Windows 专有组件保持上游默认；保留实现不代表授权读取默认信任路径。

Windows 库位于 `windows-x64/release/lib/`，链接顺序为 `libssl.lib`、`libcrypto.lib`。
头文件统一使用根目录 `include/`。非生成头文件与原始构建逐字节一致；生成头文件仅按
上述已审查规则合并和归一化，
逐文件差异完整记在平台 manifest 的 `header_configuration.shared_header_differences`。

Windows 原始构建中的 28 个生成头文件使用 CRLF，共用目录使用 LF。清单记录原始
Windows 头文件与共用头文件的逐文件差异和两侧换行统计；非生成头文件不转换换行。

头文件差异逐项清单：

- `configuration.h`：生成器注释归一化；四目标准入与平台标记、winstore、LP64/LLP64
  位宽和 RC4_INT 均按编译器内建宏分支。Windows 分支与原始生成配置相等，其他目标
  的有效宏与此前共用配置相等，禁用功能不变。
- 其余差异文件仅有生成器注释（`Makefile`/`makefile`、路径分隔符）或换行差异：
  `asn1.h`、`asn1t.h`、`bio.h`、`cmp.h`、`cms.h`、`comp.h`、`conf.h`、`core_names.h`、`crmf.h`、`crypto.h`、`ct.h`、`err.h`、`ess.h`、`fipskey.h`、`lhash.h`、`ocsp.h`、`opensslv.h`、`pkcs12.h`、`pkcs7.h`、`safestack.h`、`srp.h`、`ssl.h`、`ui.h`、`x509.h`、`x509_acert.h`、`x509_vfy.h`、`x509v3.h`。
- Windows 原始生成配置与共用头文件的全部公共头文件预处理宏逐项比较；同时用 cl
  `/W4 /WX /std:c++20` 编译包含全部公共头文件的同一翻译单元。

Windows 配置探针使用真实、语法有效的 `ssl_conf`，加载后会把默认最低协议设为 TLS 1.3、
安全级别设为 5。首次 `OPENSSL_init_ssl` 及完整 TLS 冒烟结束后，默认上下文策略均须保持
原值；最后主动加载同一个文件，证明预期副作用确实出现。这一步只用于探针正向自证，
不属于消费方允许的用法。macOS/Android 继续使用原有 fopen 探针。

### Windows 本次实际验证（2026-11-26）

- 原版源码与固定 tarball 的全部文件一致。clone 后及扩展后的两个工具自测、共用头文件与
  许可证校验通过；Windows 初次发布时，已有三个平台及根目录 include/licenses 均未改动。
  原三个平台的 Configure 参数、基础清单字段与六个归档解析结果也与修改前一致。
- 两个库的全部 1,072 个对象为 COFF x64（libssl 51、libcrypto 1,021）。逐对象无
  `/EXPORT:`、静态或调试 CRT 默认库；实际默认库指令集合为空（上游 `/Zl`），
  已确认 `_DLL`，并观察到 `__imp_malloc/free/fopen/fclose` 动态 CRT 导入。
  SDK 无调试段、PDB 引用及本机构建路径。
- `/WHOLEARCHIVE` 整库链接实测系统库为 `ws2_32.lib`、`crypt32.lib`、
  `advapi32.lib`、`user32.lib`；逐项移除均出现相应未解析符号，`gdi32.lib` 可移除。
  不使用 `/NODEFAULTLIB`；消费方须保留 `/OPT:NOICF`。
- 142 个公共头文件通过 cl `/W4 /WX /std:c++20`，clang-cl 全部公共头文件宏与
  原始生成配置完全一致。非生成文件逐字节一致；28 个生成文件的内容及换行差异已列入清单。
- cl 与 clang-cl 均从发布目录只使用 SDK 消费，完整离线冒烟通过：TLS 1.3、TLS 1.2
  AES-GCM/ChaCha20、SECLEVEL=0 的 TLS 1.0、双向数据、六次 SNI、DER 链导出、
  延后信任与不信任验证、TLS 1.3/1.2 会话复用、无自动配置副作用及探针正向自证。
- 同配置上游 `nmake test`：退出码 0，`Result: PASS`。正式测试 `Files=347, Tests=3783`，
  261 个配方通过、0 个失败、86 个跳过，测试阶段 755 秒；另有准备阶段 1 个 FIPS 配方
  因未启用 FIPS 而跳过（`Files=1, Tests=0, Result: NOTESTS`）。整个命令含测试程序构建
  耗时 1,005.8 秒。完整日志 `.local/windows-x64-make-test.log`，跳过明细另存
  `.local/windows-x64-test-summary.json`。
- gpg 缺失，官方签名校验跳过；固定 tarball SHA-256 校验通过。未使用可选 jom。
  未重新运行 macOS/Android 二进制，也未做最低 Windows 版本实机验收。

正式测试的 86 个跳过项按上游原因归类如下；均未计入执行通过：

| 原因 | 配方数 | 范围 |
| --- | ---: | --- |
| QUIC 及相关组件关闭 | 28 | QUIC 协议、qlog、优先队列、RIO poll、JSON 编码器 |
| 动态 ENGINE 关闭 | 25 | 依赖动态 ENGINE 的 TLS 消息、版本、扩展、会话等配方 |
| 非 FIPS 构建 | 5 | FIPS 配置、安装、自检等 |
| Windows、区域设置或注册表限制 | 10 | native Windows 符号/错误文本、locale、未设置注册表键、fork、rehash、HTTP/OCSP 服务、非希腊系统区域 |
| 未启用外部测试 | 7 | quiche、GOST、Kerberos、OQS、PKCS#11、pyca、tlsfuzzer |
| 其他未启用或不支持的可选能力 | 11 | TFO（2）、RC5、压缩、ACVP、AFALG、自动配置、SSLKEYLOGFILE、证书压缩、共享库加载、TLS 1.3 secrets |

| 产物 | 字节数 | SHA-256 |
| --- | ---: | --- |
| lib/libssl.lib | 2,280,350 | `57f96bbe974f5b03df30e118f61e8c0549c9f6289b7fd967d367171de107d15a` |
| lib/libcrypto.lib | 18,255,784 | `dd54db69d76b146f9559e709b27651fbfd3f7bfa123330877e8b6abed40a69be` |

逐文件大小与哈希以 [Windows 清单](windows-x64/release/manifest.json) 为准。

## 四平台头文件合并验证（2026-11-26）

四个平台的 `shared_headers` 现统一为 `include`，Windows 自有头文件副本已删除。
根目录公共头文件仅 configuration.h 发生变化，其余公共头文件、所有静态库和许可证
逐字节保持原值；仅相关清单随布局和配置更新。未重编译 OpenSSL，也未重复运行上游测试。

- LLVM 23.1.5 在 Windows 上按四个目标分别预处理，共用配置的全部宏与合并前对应
  配置相等。macOS/Android 原始配置经规范化规则得到的共用 configuration.h 也与
  Windows 原始配置的规范化结果逐字节相等。
- Windows 全部公共头文件经 cl `/W4 /WX /std:c++20` 及类型断言通过，clang-cl 与
  原始 Windows 生成头文件的全部公共宏相等；整库链接及 cl/clang-cl 离线冒烟通过。
- Android 使用 Windows 版 NDK r30，按 API 23 与新共用头文件消费原静态库，
  PJZ110（ARM64、API 35）完整离线冒烟通过，设备临时目录已清理。
- macOS arm64/x64 本次完成配置宏等价及制品哈希核对，当前 Windows 主机无法原生
  编译或运行 macOS 消费程序，本次未重跑 macOS 冒烟。前文 macOS 原生/Rosetta 结果
  属于合并前验证。日志保留在 `.local/include-merge/`。

## Linux x64 验证（2026-12-05）

发布基线为 Ubuntu 24.04、目标 glibc ≥ 2.38，C/C++ 统一使用系统 Clang，C++ 使用系统
libstdc++。本次在 Ubuntu 24.04.4、glibc 2.39 上使用
`Ubuntu clang version 18.1.3 (1ubuntu1)`，固定 OpenSSL 3.5.9 tarball 的 SHA-256
和官方主密钥 GPG 签名均通过；完整构建及构建验证耗时 133.23 秒。

- `build_openssl.py all`、SDK 打包、复验及全部离线 TLS 冒烟通过；包括 TLS 1.3/1.2
  会话复用、TLS 1.2 AES-GCM/ChaCha20、TLS 1.0、六次 SNI、DER 链、延后信任/不信任
  校验和无自动配置读取。两个工具自测通过。
- 1,071 个对象（ssl 51、crypto 1,020）的成员名称、对象数量与替换前完全相同；
  已定义 GLOBAL/WEAK 符号集合分别为 1,221 和 8,861，逐项相同，全部为 HIDDEN。
  每个对象均为 ELF64 x86-64 可重定位对象、以 ELF 魔数开头，无调试段或 LLVM bitcode。
- 禁用功能列表及原因完全相同，Configure 参数保持原值；未增加 LTO、`-march` 或 `-mtune`。
  142 个原始公共头文件及按既有规则生成的共享头文件均与替换前逐字节相同；所有公共头
  文件通过 Clang++ C++20 编译，根目录 include 和其他平台清单均未修改。
- `--whole-archive` 消费测试最高引用仍为 `GLIBC_2.38`；相较旧版，版本集合不再引用
  `GLIBC_2.4`、`GLIBC_2.15`。Clang++ 链接产物的动态依赖为 `libstdc++.so.6`、
  `libm.so.6`、`libgcc_s.so.1`、`libc.so.6`；原先仅为 `libc.so.6`。这是 C++ 消费
  测试的驱动隐式依赖；静态 OpenSSL 库仍是 C 库，显式系统库仍只有 pthread。
- 静态库大小：`libssl.a` 从 1,460,660 字节变为 1,438,236 字节；`libcrypto.a` 从
  12,687,072 字节变为 11,456,544 字节。逐文件 SHA-256 见 Linux 平台 manifest。

- 同配置上游 `make -j2 test`：退出码 0、`Result: PASS`，`Files=347, Tests=4005`；
  270 个配方通过、77 个跳过、0 个失败，测试阶段 436 秒，
  含测试程序构建的完整命令耗时 535.83 秒。准备阶段另有 1 个 FIPS 配方跳过
  （`Files=1, Tests=0, Result: NOTESTS`），未计为执行通过。正式跳过项包括关闭的 QUIC、
  动态 ENGINE、FIPS、自动配置、共享库、外部测试及不适用的系统或可选功能。

完整日志、耗时和逐项跳过原因分别位于忽略的 `.local/clang-linux-x64-make-test.log`、
`.local/clang-linux-x64-make-test.time`、`.local/clang-linux-x64-validation.json`；
构建、打包、复验与离线冒烟日志同样保存在 `.local/clang-linux-x64-*`。

## iOS arm64

`ios-arm64/release/lib/` 提供 `libssl.a` 和 `libcrypto.a`，保留上游汇编优化，
全部全局定义按 macOS 的 `nmedit -p` 规则隐藏。消费方无需额外宏或显式系统 framework/库，
使用 Apple C++ 驱动依次链接 `libssl.a`、`libcrypto.a`。

共用 `configuration.h` 按编译器的 `__ENVIRONMENT_IPHONE_OS_VERSION_MIN_REQUIRED__`
区分 iOS 和 macOS；上游 iOS 配置要求 `OPENSSL_SYS_iOS`、`OPENSSL_NO_ASYNC` 及
`RC4_INT=unsigned char`。六目标预处理宏等价检查通过，旧五目标的展开语义和平台清单
保持不变；头文件清单已更新。旧平台清单中配置头哈希通过移除仅 iOS 的已知条件分支后
恢复的原始字节校验，不要求改写这些清单。

本机已完成构建、打包、全部六平台清单校验、逐对象 IOS/arm64/minos 14.0/sdk 26.2、
无 bitcode/本机路径、符号隐藏、整库链接和既有 C++20 消费冒烟链接。
**仅链接验证，未在设备运行**；TLS、随机数、证书和默认配置读取的运行时冒烟，
留到 OGPlay iOS App 上真机验证，不以 macOS 结果代替。
