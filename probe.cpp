#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0601
#define MAXPATHLEN 260
#include <windows.h>
#include <psapi.h>
#include <cstdio>
#include <cstring>
#include <string>
#include <cstdlib>
#include <cwchar>

// Standalone adapter. Only exercise getBuffer, replace, resize and Windows path comparison.

struct PathName : std::string {
    char* getBuffer(size_t n) { resize(n); return data(); }
    bool operator!=(const char* rhs) const { return _stricmp(c_str(),rhs)!=0; }
};
// The only simulated API in the denial cases is QueryDosDeviceA.
static bool deny = false;
static int denied = 0;
static DWORD lookupError=0;
static DWORD testDos(LPCSTR dev, LPSTR out, DWORD size) {
    if (!deny) {
        const DWORD r = QueryDosDeviceA(dev, out, size);
        if (!r) lookupError=GetLastError();
        return r;
    }
    ++denied;
    SetLastError(ERROR_ACCESS_DENIED);
    return 0;
}
#undef QueryDosDevice
#define QueryDosDevice testDos
#include "dos.inc"
#undef QueryDosDevice
#include "nt.inc"

static bool before(void* address, const char* expanded_filename) {
    PathName mappedName;
    #include "baseline.inc"
        return false;
    return true;
}
static bool after(void* address, const char* expanded_filename, HANDLE file_handle) {
    PathName mappedName;
    #include "candidate.inc"
        return false;
    return true;
}

static int failures = 0, checks = 0;
static void check(const char* label, bool result) {
    ++checks; failures += !result;
    std::printf("%s  %s\n", result ? "PASS" : "FAIL", label);
}
static void require(bool result, const char* op) {
    if (!result) { std::printf("SETUP FAILED %s %lu\n", op, GetLastError()); std::exit(2); }
}
static HANDLE openFile(const std::wstring& name) {
    HANDLE h = CreateFileW(name.c_str(), GENERIC_READ|GENERIC_WRITE, FILE_SHARE_READ|FILE_SHARE_WRITE,
                          nullptr, CREATE_NEW, FILE_ATTRIBUTE_TEMPORARY, nullptr);
    require(h!=INVALID_HANDLE_VALUE, "CreateFileW"); return h;
}
static void run(const std::wstring& first, const std::wstring& second) {
    const wchar_t* path1=first.c_str(); const wchar_t* path2=second.c_str();
    HANDLE h1 = openFile(path1), h2 = openFile(path2);
    HANDLE hm = CreateFileMappingW(h1, nullptr, PAGE_READWRITE, 0, 4096, nullptr);
    require(hm != nullptr, "CreateFileMappingW");
    void* v = MapViewOfFile(hm,FILE_MAP_WRITE,0,0,0);
    require(v != nullptr, "MapViewOfFile");
    char dos[261]{};
    require(WideCharToMultiByte(CP_ACP,0,path1,-1,dos,261,nullptr,nullptr)>0,"convert");
    WCHAR byHandle[261]{}, byView[261]{};
    DWORD a = GetFinalPathNameByHandleW(h1,byHandle,261,VOLUME_NAME_NT), ae = GetLastError();
    DWORD b = GetMappedFileNameW(GetCurrentProcess(),v,byView,261), be = GetLastError();
    std::printf("NT path lengths %lu / %lu, lookup errors %lu / %lu, equal=%d\n",a,b,a?0:ae,b?0:be,
        int(a && a<261 && a==b && std::memcmp(byHandle,byView,a*sizeof(WCHAR))==0));
    lookupError=0;
    bool old=before(v,dos);
    DWORD oldError=lookupError;
    lookupError=0;
    bool now=after(v,dos,h1);
    std::printf("NATIVE API: original=%d, patched=%d, QueryDosDeviceA errors %lu / %lu\n",
        int(old),int(now),oldError,lookupError);
    check("patched verifies a real matching view",now);
    check("same mapped file", mappedFileMatchesHandle(v,h1));
    check("different file, same path length", !mappedFileMatchesHandle(v,h2));
    check("invalid handle", !mappedFileMatchesHandle(v,INVALID_HANDLE_VALUE));
    check("null address", !mappedFileMatchesHandle(nullptr,h1));
    std::puts("SIMULATED DOS lookup failure only, real mapped file and file handle");
    char other[261]{};
    require(WideCharToMultiByte(CP_ACP,0,path2,-1,other,261,nullptr,nullptr)>0,"convert second path");
    deny = true; denied=0;
    check("original rejects when DOS lookup denied", !before(v,dos));
    check("patched accepts matching file when DOS lookup denied", after(v,dos,h1));
    check("patched rejects different file when DOS lookup denied", !after(v,other,h2));
    check("patched rejects invalid handle when DOS lookup denied", !after(v,dos,INVALID_HANDLE_VALUE));
    check("DOS lookup returned ERROR_ACCESS_DENIED on each attempt", denied==4);
    deny = false;
    require(UnmapViewOfFile(v),"UnmapViewOfFile");
    check("address after unmap", !mappedFileMatchesHandle(v,h1));
    CloseHandle(hm); CloseHandle(h2); CloseHandle(h1);
    require(DeleteFileW(path1),"delete 1"); require(DeleteFileW(path2),"delete 2");
}
int main() {
    WCHAR dir[261]{};
    DWORD n=GetTempPathW(261,dir);
    require(n>2 && n<190 && dir[1]==L':' && GetDriveTypeW(std::wstring(dir,3).c_str())==DRIVE_FIXED,
        "Need a short local TEMP folder on a fixed drive");
    WCHAR full[261]{};
    DWORD len=GetLongPathNameW(dir,full,261);
    require(len>0 && len<190,"GetLongPathNameW");
    WCHAR dev[]={dir[0], L':', 0}, answer[4096]{};
    char adev[]={static_cast<char>(dir[0]),':',0}, aanswer[4096]{};
    DWORD w=QueryDosDeviceW(dev,answer,4096); DWORD werr=w?0:GetLastError();
    DWORD a=QueryDosDeviceA(adev,aanswer,4096); DWORD aerr=a?0:GetLastError();
    std::printf("Real QueryDosDevice on test drive, errors A=%lu W=%lu\n",aerr,werr);
    std::wstring work=std::wstring(full)+(full[len-1]==L'\\'?L"":L"\\")+L"fb9477-"+std::to_wstring(GetCurrentProcessId())+L"-"+std::to_wstring(GetTickCount64());
    require(CreateDirectoryW(work.c_str(),nullptr),"private test directory");
    std::puts("ASCII filenames");
    run(work+L"\\test-a.tmp",work+L"\\test-b.tmp");
    std::puts("Unicode filenames");
    run(work+L"\\test-\u0416\u6587.tmp",work+L"\\test-\u0416\u5b57.tmp");
    require(RemoveDirectoryW(work.c_str()),"remove test directory");
    std::printf("%d/%d checks passed\n",checks-failures,checks);
    return failures?1:0;
}
