# OpenSSL SDK 维护工具

## Linux x64

需要 Linux x86_64、Clang/Clang++、Perl、GNU Make、binutils、curl、Python 3.12+；
存在 gpg 时必须通过固定官方密钥的签名校验。沿用固定 OpenSSL 3.5.9 与原有功能裁剪，
使用上游 `linux-x86_64` 目标，保留汇编、PIC 和 pthread。

```sh
python3 tools/build_openssl.py all --platform linux --cpu x64 --jobs 2
python3 tools/package_openssl_sdk.py package --build .local/linux-x64 --destination .
python3 tools/package_openssl_sdk.py verify --sdk linux-x64/release
python3 tools/smoke_openssl_sdk.py --sdk linux-x64/release
```

重新打包前移走或删除旧的 `linux-x64/`，确保打包目标目录不存在。
公共头文件已支持 Linux x64；升级或重建共用头文件可用
`package-headers --build .local/linux-x64 --headers .local/openssl-sdk/include`，
必须比较所有头文件并同步清单绑定的配置哈希后再发布。
Linux SDK 归档副本通过逐对象 ELF 符号表把已定义的 GLOBAL/WEAK 符号设为 HIDDEN，
保留绑定、索引和重定位；原始上游归档保持不变。
检查全部对象架构、无调试段、隐藏符号、禁用功能和整库链接，随后运行离线 TLS 测试。
上游测试：在 `.local/linux-x64/` 中运行 `make -j2 test`。

消费时使用根目录 `include/`，按顺序链接 `linux-x64/release/lib/libssl.a`、
`libcrypto.a`，并使用 `-pthread`。本机 glibc 2.39 构建的整库链接测试引用最高
`GLIBC_2.38`，发布目标为 glibc ≥ 2.38。详细依赖记录在平台清单中。

2026-12-05 在 Ubuntu 24.04.4、glibc 2.39 上使用系统
`Ubuntu clang version 18.1.3 (1ubuntu1)` 构建，C++ 使用系统 libstdc++。
固定 tarball SHA-256 和官方 GPG 主密钥签名均通过；编译、打包、复验、整库链接及全部
离线 TLS 冒烟通过。1,071 个 ELF64 x86-64 对象（ssl 51、crypto 1,020）、已定义全局
符号集合与禁用功能列表均与替换前相同，全部符号已隐藏，无调试段和 LLVM bitcode。
142 个原始及共享公共头文件逐字节不变，通过 Clang++ C++20 编译。
整库消费产物最高 GLIBC 引用仍为 2.38；Clang++ 隐式系统依赖及库大小变化见根目录 README。
清单的 Linux `toolchain` 字段记录 `clang --version` 首行，打包及复验会校验该值。
同配置上游 `make -j2 test` 为 PASS：347 个正式配方，270 通过、77 跳过、0 失败，
4,005 项断言，测试阶段 436 秒，含测试程序构建共 535.83 秒。
准备阶段另有 1 个 FIPS 配方跳过（`Result: NOTESTS`）；跳过项不计为执行通过。
完整上游日志为 `.local/clang-linux-x64-make-test.log`，逐项跳过原因及比较摘要为
`.local/clang-linux-x64-validation.json`；其他日志和耗时均保存在 `.local/clang-linux-x64-*`。

macOS/Android 需要 Python 3.12+、系统 Perl、make、curl 和 Apple Command Line Tools。
Windows 原生工具及命令见文末。
Android 使用 `~/Library/Android/sdk/ndk/30.0.16248370`，可用 `--android-sdk`
更换 SDK 根目录。源码固定版本与哈希写在 `build_openssl.py`，不依赖环境变量选择版本。

## 构建和源码核对

```sh
python3 tools/build_openssl.py all --platform macos --cpu arm64
python3 tools/build_openssl.py all --platform macos --cpu x64
python3 tools/build_openssl.py all --platform android --cpu arm64
python3 tools/build_openssl.py print-config --platform android --cpu arm64
```

也可分别执行 `sync / configure / build / verify`。`--jobs` 控制 make 并发数；
默认源码为 `openssl/`、输出为 `.local/<platform>-<cpu>/`，可用 `--source`、
`--output` 更换。依次配置三个目标，共用只读上游源码；各目标独立进行目录外构建。
已有源码与固定 tarball 的任一原始文件不一致时失败；压缩包哈希不符时也失败。
存在 gpg 时下载 `.asc` 和官网公钥，在临时密钥环内校验官方主密钥签名，
无 gpg 时明确记录跳过，结果在 `.local/source-verification.json`。

`build` 只执行 `make build_libs`，SDK 副本位于输出目录 `sdk/`。公开头文件由
原始 `include/openssl/*.h` 加 configdata 声明的生成头文件组成；不复制 `.h.in`
或内部头文件。上游汇编的全局符号在 SDK 副本上统一设为隐藏。

macOS 编译和汇编均由 `--target=<arch>-apple-macos13.3` 固定最低版本，x64 在
Apple Silicon 上直接交叉编译。Android 使用 NDK r30 的 android-arm64 目标和
`-D__ANDROID_API__=23`。清单用 `<NDK>` 表示 NDK 根目录，不保存本机目录。

`verify` 解析每个归档对象：macOS 检查 CPU、每个对象的 LC_BUILD_VERSION
和 DWARF 段，再用 `nm -m` 验证全部已定义外部符号是 private external；
Android 逐对象检查 AArch64 ELF，再以 `llvm-readelf -sW/-SW` 检查 HIDDEN 和调试段。
同时扫描本机绝对路径、关键 API、禁用实现和动态加载函数引用。
随后使用 `force_load` 或 `--whole-archive` 链接全部对象；Android 另外读取
链接产物的 `.note.android.ident`，确认 API 23。结果及实际动态依赖写入
`ogplay-openssl-manifest.json`。

## 暂存和发布

```sh
python3 tools/package_openssl_sdk.py package-headers
python3 tools/package_openssl_sdk.py package-licenses
python3 tools/package_openssl_sdk.py package --build .local/macos-arm64
python3 tools/package_openssl_sdk.py package --build .local/macos-x64
python3 tools/package_openssl_sdk.py package --build .local/android-arm64
```

默认暂存根目录为 `.local/openssl-sdk`。所有生成目标必须不存在，采用临时目录
完成后改名，防止覆盖已有发布物。`--destination` 更换暂存根，`--headers`、
`--licenses` 可指定共享目录目标。

`package-headers` 默认比较三个构建结果，也可重复传入 `--build` 指定目标。
configuration.h 的平台标记、LP64/LLP64 位宽、winstore 和 RC4_INT 差异在同一个
文件内按目标宏选择，不增加配置分发头文件，不修改上游源码。Windows 生成头文件
仅归一化 CRLF 和已知生成器注释；非生成文件及其余差异必须逐字节一致，否则失败。每个目标都会用对应编译器的 `-dM` 输出证明
合并配置与原始配置的全部预处理宏相等。平台打包再次核对共用头文件并记录等价结果。

首次发布先验证暂存包，再将 `include/`、`licenses/` 和三个平台目录整体移到
仓库根目录。更新时使用新的暂存根目录，不覆盖已存在的包。

```sh
python3 tools/package_openssl_sdk.py verify --sdk macos-arm64/release
python3 tools/package_openssl_sdk.py verify --sdk macos-x64/release
python3 tools/package_openssl_sdk.py verify --sdk android-arm64/release
python3 tools/package_openssl_sdk.py verify-headers
python3 tools/package_openssl_sdk.py verify-licenses
python3 tools/build_openssl.py --self-test
python3 tools/package_openssl_sdk.py --self-test
```

平台复验会验证文件集合、大小和哈希、头文件、许可证、对象属性，并重新执行整库链接。
清单的 `shared_headers` 为空字符串时表示本平台 release/include，`include` 表示根目录
共用头文件。当前四个平台均使用后者，许可证共用根目录 licenses。

## 离线消费冒烟

```sh
python3 tools/smoke_openssl_sdk.py --sdk macos-arm64/release
python3 tools/smoke_openssl_sdk.py --sdk macos-x64/release
python3 tools/smoke_openssl_sdk.py --sdk android-arm64/release --serial <设备序列号>
```

冒烟只使用包内公共头文件、静态库和清单消费参数；无网络访问。
macOS arm64 原生运行，x64 先检查 Rosetta，缺少时完成链接后明确报告跳过运行。
Android 检查设备 ABI/API，在 `/data/local/tmp/ogplay-openssl-<随机值>` 运行，
无论成败都删除临时目录；多设备必须使用 `--serial`。

程序运行时通过 EVP_PKEY_Q_keygen 创建 RSA 密钥和自签证书，以 BIO pair 连接同进程
客户端/服务端，核对 TLS 1.3、TLS 1.2 AES-GCM、TLS 1.2 ChaCha20、SECLEVEL=0 的
TLS 1.0 握手、协商版本、套件和双向数据。每个连接都验证 SNI。
客户端使用 SSL_VERIFY_NONE 完成握手，随后将对端链导出 DER，重新解析后用独立
X509_STORE 验证信任和不信任两种结果及主机名。TLS 1.3 和 TLS 1.2 均检查第二次连接
客户端与服务端 SSL_session_reused。

配置读取检查覆盖 OpenSSL 的 stdio BIO 文件入口：消费程序提供 fopen/fopen64
探针，设置有意无效的 OPENSSL_CONF，将 OPENSSL_init_ssl(0, nullptr) 作为首次
OpenSSL 调用，要求初始化期间文件打开次数为零且无配置错误；随后用 BIO_new_file
证实探针确实被链接调用，并要求后续 TLS 运行期间也没有文件打开。
探针通过 open + fdopen 转发，不需要 dlsym、外部追踪器或 Android root。
此检查针对默认初始化的自动读取，不承诺禁止调用方主动调用配置加载 API。

macOS arm64 还需在与打包相同的 Configure 配置下执行完整上游测试：

```sh
cd .local/macos-arm64
make -j12 test > ../macos-arm64-make-test.log 2>&1
```

这是上游测试构建，会在忽略的构建目录生成测试程序及 openssl 命令行程序，均不打包。
测试日志保留在 `.local/`。有些上游测试会因 macOS 或禁用配置自动跳过，应保留上游
实际统计，不把跳过记成执行通过。

## Windows 原生构建、打包与验证

需要 VS 2026 C++ 桌面工具及 Windows SDK、Strawberry Perl、官方 NASM、Python 3.12+、
curl、LLVM（llvm-readobj、llvm-nm、llvm-objcopy、clang-cl）。缺少必需工具即停止，
脚本不自动安装。用 vswhere 选择最新 VS，导入该实例的 x64 开发环境；版本写入 manifest。
本次使用 nmake，不使用 jom；`--jobs` 不改变 nmake 的串行执行。

在 PowerShell 中，将下例的占位目录替换为本机实际目录：

```powershell
$env:SKIA_LLVM = '<LLVM根目录>'
$perl = '<Strawberry Perl根目录>/perl/bin/perl.exe'
python tools/build_openssl.py all --platform windows --cpu x64 --perl $perl
python tools/build_openssl.py print-config --platform windows --cpu x64
```

也可分别执行 `sync / configure / build / verify`。默认构建目录 `.local/windows-x64/`，
SDK 副本 `.local/windows-x64/sdk/`；`--llvm` 可覆盖 SKIA_LLVM。
上游 VC-WIN64A 的 `/MT /Zl` 由最后生效的 Configure CFLAGS `/MD` 覆盖，
编译探针确认 `_DLL`。SDK 副本去除调试段，原始库仍保留，便于同配置上游测试。
逐对象以 COFF 解析及 llvm-readobj 双重检查 0x8664、CRT 默认库、无导出、无调试段及
PDB 引用，再扫描本机路径、关键符号、禁用对象和动态加载引用。
Configure 变量还使用 `/experimental:deterministic /pathmap:<SOURCE>=openssl` 中性化
内联头文件的 __FILE__；SDK 内 info/cversion 的 compiler_flags 诊断字符串等长替换
路径占位符并去掉已剥离的 /Zi /Fd PDB 元数据。原始构建产物不改。
消费链接必须保留清单 `/OPT:NOICF`，本机实测去调试库启用 ICF 会导致 RSA 失败。
DSO 后端空对象不得有任何外部定义或引用；系统兼容探测的 LoadLibraryA/GetProcAddress
仅允许已审查的 cryptlib/bio_addr 对象，结果逐项记入清单。
系统库先用候选全集整库链接，再逐项移除并重链，根据未解析符号记录实际所需项。

Windows 通过同一 `package-headers` 规则生成四平台共用配置。默认仍比较原三个
macOS/Android 构建；可重复传入 --build 指定已有构建，Windows 单独构建也可生成
相同的共用头文件。随后各平台打包均核对自身原始配置与共用头文件是否等价。

```powershell
New-Item -ItemType Directory .local/openssl-sdk
Copy-Item -Recurse licenses .local/openssl-sdk/licenses
python tools/package_openssl_sdk.py package-headers --build .local/windows-x64 --headers .local/openssl-sdk/include --perl $perl
python tools/package_openssl_sdk.py package --platform windows --cpu x64 --build .local/windows-x64 --perl $perl
python tools/package_openssl_sdk.py verify --platform windows --cpu x64 --sdk .local/openssl-sdk/windows-x64/release --perl $perl
python tools/smoke_openssl_sdk.py --platform windows --cpu x64 --sdk .local/openssl-sdk/windows-x64/release --compiler both --perl $perl
```

目标必须不存在，临时目录完成后改名。验证通过后，将暂存的 `windows-x64/` 整体移至
仓库根目录（根目录对应目标也必须不存在），增加平台时不覆盖已有发布目录；更新共用头文件时先在新暂存根验证，再整体替换发布布局。
平台复验核对共用头文件清单、配置绑定哈希和平台文件哈希，并执行整库链接；原始头文件
差异在打包时审查并记入清单。
Windows 包的 shared_headers 为 include，仅发布静态库与平台清单，不包含自有 include。
非生成头文件与原始构建逐字节相等，生成文件按已审查规则合并，差异逐项记录。打包时 cl `/W4 /WX /std:c++20` 检查全部公共头文件，
clang-cl `/E /clang:-dM /clang:--target=x86_64-pc-windows-msvc` 比较全部宏。

```powershell
python tools/package_openssl_sdk.py verify-headers
python tools/package_openssl_sdk.py verify-licenses
python tools/build_openssl.py --self-test
python tools/package_openssl_sdk.py --self-test
python tools/package_openssl_sdk.py verify --platform windows --cpu x64 --sdk windows-x64/release --perl $perl
python tools/smoke_openssl_sdk.py --platform windows --cpu x64 --sdk windows-x64/release --compiler msvc --perl $perl
python tools/smoke_openssl_sdk.py --platform windows --cpu x64 --sdk windows-x64/release --compiler clang-cl --perl $perl
```

冒烟只使用 SDK 头文件、静态库与清单中的消费参数，用 cl 和 clang-cl 各自编译运行，
两者均为 `/std:c++20 /MD /EHsc`。Windows 使用有效配置的可观测副作用与正向自证，
无需拦截 /MD 的 `__imp_fopen`；TLS、SNI、DER、延后验证和会话复用沿用同一 C++ 用例。
默认 `--compiler both` 执行两套；不传平台参数时继续从清单识别目标。

同配置上游测试需在脚本所选 VS 的 x64 开发环境中运行，Perl、NASM 在 PATH 中：

```powershell
Push-Location .local/windows-x64
nmake test > ../windows-x64-make-test.log 2>&1
Pop-Location
```

完整日志留在 `.local/windows-x64-make-test.log`。仅将原始上游通过/失败/跳过统计写入
结果，不把跳过算作执行通过。测试构建的命令行程序、测试程序与 PDB 均不打包。

## iOS arm64

需要 Xcode 26.3 和 iPhoneOS 26.2，最低 iOS 14.0，仅真机 arm64。
工具通过 `xcrun --sdk iphoneos --show-sdk-path` 和 `-f clang` 查询工具链，
使用上游 `ios64-xcrun`，显式目标和最低版本覆盖上游默认值。
为避免诊断字符串记录本机路径，编译使用输出目录中的相对 `ios-sdk` 符号链接。
输出目录生成的 `ios-sdk-version.h` 只为汇编输入提供 `.build_version` 的 SDK 字段；
C 代码不受影响，上游源码未修改。所有中间文件和日志在 `.local/`。

```sh
python3 tools/build_openssl.py all --platform ios --cpu arm64
# 首次加入 iOS 共用分支时，先暂存并检查；目标目录必须不存在。
python3 tools/package_openssl_sdk.py package-headers --build .local/ios-arm64 --headers .local/ios-headers
python3 tools/package_openssl_sdk.py verify-configurations --build .local/ios-arm64
python3 tools/package_openssl_sdk.py package --platform ios --cpu arm64 --build .local/ios-arm64 --destination .
python3 tools/package_openssl_sdk.py verify --sdk ios-arm64/release
python3 tools/package_openssl_sdk.py verify-manifests --destination .
python3 tools/smoke_openssl_sdk.py --sdk ios-arm64/release
```

仓库已包含六平台共用头文件；`package-headers` 生成的新头文件必须与根目录相同，
不能覆盖公共目录中的其他文件。`verify-configurations` 对旧五目标比较旧配置视图的
全部预处理宏，对 iOS 比较上游实际生成配置的全部宏。
`verify-manifests` 校验全部平台及共用目录的文件集合、大小、SHA-256 和配置绑定；
不会尝试在 macOS 上执行其他平台程序。新平台 `verify` 另做逐对象和整库链接验证。
冒烟入口仅编译链接 `smoke_openssl.cpp`，可执行文件保留在 `.local/ios-link-smoke/`，
不运行、不连接设备。运行时冒烟留待 OGPlay iOS App 真机验证。
