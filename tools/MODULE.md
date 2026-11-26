# OpenSSL SDK 维护工具契约

工具只读取固定官方源码，并在独立输出目录构建、验证和暂存 SDK，不修改 OGPlay。
版本、SHA-256、配置与目标工具链由 build_openssl.py 固定；已存在源码必须逐文件
符合固定 tarball。支持 macOS arm64/x64、Android arm64 与 Windows x64，后续平台通过目标与
工具链分支扩展，不将其他平台结果视为已验证。

发布内容只含静态库、公共头文件、许可证与清单。所有生成目录必须不存在；
四个平台共用根目录 include；configuration.h 仅按编译目标选择平台标记、LP64/LLP64
位宽、winstore 与 RC4_INT 的已审查差异。Windows 生成头文件可将 CRLF 和已知生成器
注释归一化；非生成文件必须逐字节一致，其余差异一律拒绝。共用配置须与对应目标原始
生成配置的全部预处理宏相等，不改写上游源码或原始构建输出。
发布清单 shared_headers 统一为 include，shared_licenses 为 licenses，均相对于 SDK 根目录。
清单必须记录实际对象验证和整库链接结果，不把运行跳过记为通过。

汇编优化保留；macOS/Android SDK 副本的所有全局定义必须隐藏；Windows 逐对象禁止导出，
必须为 COFF x64、动态 release CRT（/MD 且定义 _DLL），允许 /Zl 无默认库，禁止静态/调试 CRT。
SDK 无调试段、PDB 引用和本机路径；原始源码与构建库不改写。Windows 保留上游受保护
OPENSSLDIR；系统库由整库链接实测，消费使用 MSVC 和 clang-cl 双验证，并保留
清单中的 /OPT:NOICF。SDK 仅对 compiler_flags 诊断元数据作等长路径中性化与已剥离
调试选项清理，不改变指令或重定位。Windows 系统兼容加载引用按对象显式审查，
DSO 后端空对象不得有外部定义或引用。
不加载真实配置、CA 或外部 provider；上游保留的 QUIC TLS API 和 DSO 空后端入口
属于明确支持边界，禁用检查针对内置 QUIC、ENGINE 和真实 DSO 加载后端。
冒烟程序只消费 SDK，且不得访问网络。
