// Windows Shell recycle-only bridge. Compiled in an STA PowerShell child process.
// Contracts: Microsoft IFileOperation::SetOperationFlags; PreDeleteItem;
// PostDeleteItem (psiNewlyCreated is NULL for permanent deletion).
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

namespace CodexCleaner
{
    [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IShellItem
    {
        [PreserveSig] int BindToHandler(IntPtr context, ref Guid handler, ref Guid iid, out IntPtr result);
        [PreserveSig] int GetParent(out IShellItem parent);
        [PreserveSig] int GetDisplayName(uint type, out IntPtr name);
        [PreserveSig] int GetAttributes(uint mask, out uint attributes);
        [PreserveSig] int Compare(IShellItem other, uint hint, out int order);
    }

    [ComVisible(true), Guid("04B0F1A7-9490-44BC-96E1-4296A31252E2"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IFileOperationProgressSink
    {
        [PreserveSig] int StartOperations();
        [PreserveSig] int FinishOperations(int result);
        [PreserveSig] int PreRenameItem(uint flags, IShellItem item, [MarshalAs(UnmanagedType.LPWStr)] string name);
        [PreserveSig] int PostRenameItem(uint flags, IShellItem item, [MarshalAs(UnmanagedType.LPWStr)] string name, int result, IShellItem created);
        [PreserveSig] int PreMoveItem(uint flags, IShellItem item, IShellItem destination, [MarshalAs(UnmanagedType.LPWStr)] string name);
        [PreserveSig] int PostMoveItem(uint flags, IShellItem item, IShellItem destination, [MarshalAs(UnmanagedType.LPWStr)] string name, int result, IShellItem created);
        [PreserveSig] int PreCopyItem(uint flags, IShellItem item, IShellItem destination, [MarshalAs(UnmanagedType.LPWStr)] string name);
        [PreserveSig] int PostCopyItem(uint flags, IShellItem item, IShellItem destination, [MarshalAs(UnmanagedType.LPWStr)] string name, int result, IShellItem created);
        [PreserveSig] int PreDeleteItem(uint flags, IShellItem item);
        [PreserveSig] int PostDeleteItem(uint flags, IShellItem item, int result, IShellItem created);
        [PreserveSig] int PreNewItem(uint flags, IShellItem destination, [MarshalAs(UnmanagedType.LPWStr)] string name);
        [PreserveSig] int PostNewItem(uint flags, IShellItem destination, [MarshalAs(UnmanagedType.LPWStr)] string name, [MarshalAs(UnmanagedType.LPWStr)] string template, uint attributes, int result, IShellItem created);
        [PreserveSig] int UpdateProgress(uint total, uint completed);
        [PreserveSig] int ResetTimer();
        [PreserveSig] int PauseTimer();
        [PreserveSig] int ResumeTimer();
    }

    [ComImport, Guid("947AAB5F-0A5C-4C13-B4D6-4BF7836FC9F8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IFileOperation
    {
        [PreserveSig] int Advise(IFileOperationProgressSink sink, out uint cookie);
        [PreserveSig] int Unadvise(uint cookie);
        [PreserveSig] int SetOperationFlags(uint flags);
        [PreserveSig] int SetProgressMessage([MarshalAs(UnmanagedType.LPWStr)] string message);
        [PreserveSig] int SetProgressDialog(IntPtr dialog);
        [PreserveSig] int SetProperties(IntPtr changes);
        [PreserveSig] int SetOwnerWindow(IntPtr window);
        [PreserveSig] int ApplyPropertiesToItem(IShellItem item);
        [PreserveSig] int ApplyPropertiesToItems(IntPtr items);
        [PreserveSig] int RenameItem(IShellItem item, [MarshalAs(UnmanagedType.LPWStr)] string name, IFileOperationProgressSink sink);
        [PreserveSig] int RenameItems(IntPtr items, [MarshalAs(UnmanagedType.LPWStr)] string name);
        [PreserveSig] int MoveItem(IShellItem item, IShellItem destination, [MarshalAs(UnmanagedType.LPWStr)] string name, IFileOperationProgressSink sink);
        [PreserveSig] int MoveItems(IntPtr items, IShellItem destination);
        [PreserveSig] int CopyItem(IShellItem item, IShellItem destination, [MarshalAs(UnmanagedType.LPWStr)] string name, IFileOperationProgressSink sink);
        [PreserveSig] int CopyItems(IntPtr items, IShellItem destination);
        [PreserveSig] int DeleteItem(IShellItem item, IFileOperationProgressSink sink);
        [PreserveSig] int DeleteItems(IntPtr items);
        [PreserveSig] int NewItem(IShellItem destination, uint attributes, [MarshalAs(UnmanagedType.LPWStr)] string name, [MarshalAs(UnmanagedType.LPWStr)] string template, IFileOperationProgressSink sink);
        [PreserveSig] int PerformOperations();
        [PreserveSig] int GetAnyOperationsAborted([MarshalAs(UnmanagedType.Bool)] out bool aborted);
    }

    public sealed class RecycleEvidence
    {
        public bool success;
        public string original_path;
        public string destination;
        public string shell_parsing_name;
        public string stage;
        public string error;
        public uint operation_flags;
        public uint pre_flags;
        public uint post_flags;
        public int pre_count;
        public int post_count;
        public int delete_item_calls;
        public int? operation_hresult;
        public int? delete_hresult;
        public int? finish_hresult;
        public bool? aborted;
        public bool source_missing;
        public bool destination_exists;
    }

    [ComVisible(true), ClassInterface(ClassInterfaceType.None)]
    public sealed class RecycleSink : IFileOperationProgressSink
    {
        public const int Abort = unchecked((int)0x80004004); // E_ABORT cancels pending operations.
        private readonly RecycleEvidence evidence;
        public RecycleSink(RecycleEvidence evidence) { this.evidence = evidence; }
        private int Refuse(string reason) { if (evidence.error == null) evidence.error = reason; return Abort; }
        public int StartOperations() { return 0; }
        public int FinishOperations(int result) { evidence.finish_hresult = result; return 0; }
        public int PreDeleteItem(uint flags, IShellItem item)
        {
            evidence.pre_count++;
            evidence.pre_flags = flags;
            try
            {
                string actual = WindowsRecycle.Name(item, 0x80058000); // SIGDN_FILESYSPATH
                string reason = WindowsRecycle.PreDeletePolicy(flags, evidence.original_path, actual);
                if (reason != null) return Refuse(reason);
                if (evidence.pre_count != 1) return Refuse("Multiple delete callbacks were refused; only the whole selected item is authorized.");
                return 0;
            }
            catch (Exception error) { return Refuse("Cannot verify the pending delete: " + error.Message); }
        }
        public int PostDeleteItem(uint flags, IShellItem item, int result, IShellItem created)
        {
            evidence.post_count++;
            evidence.post_flags = flags;
            evidence.delete_hresult = result;
            try
            {
                if (result < 0) return Refuse("Windows reported a failed or canceled recycle operation.");
                if ((flags & 0x80) == 0 || created == null)
                    return Refuse("Windows did not supply a recycled item; inspect the source and Recycle Bin before retrying.");
                evidence.shell_parsing_name = WindowsRecycle.Name(created, 0x80028000); // SIGDN_DESKTOPABSOLUTEPARSING
                evidence.destination = WindowsRecycle.Name(created, 0x80058000);
                if (evidence.post_count != 1) return Refuse("Multiple completed items are outside the confirmed scope.");
                return 0;
            }
            catch (Exception error) { return Refuse("Cannot verify the recycled item: " + error.Message); }
        }
        public int PreRenameItem(uint f, IShellItem i, string n) { return Refuse("Unexpected rename operation."); }
        public int PostRenameItem(uint f, IShellItem i, string n, int r, IShellItem c) { return Abort; }
        public int PreMoveItem(uint f, IShellItem i, IShellItem d, string n) { return Refuse("Unexpected move operation."); }
        public int PostMoveItem(uint f, IShellItem i, IShellItem d, string n, int r, IShellItem c) { return Abort; }
        public int PreCopyItem(uint f, IShellItem i, IShellItem d, string n) { return Refuse("Unexpected copy operation."); }
        public int PostCopyItem(uint f, IShellItem i, IShellItem d, string n, int r, IShellItem c) { return Abort; }
        public int PreNewItem(uint f, IShellItem d, string n) { return Refuse("Unexpected creation operation."); }
        public int PostNewItem(uint f, IShellItem d, string n, string t, uint a, int r, IShellItem c) { return Abort; }
        public int UpdateProgress(uint total, uint completed) { return 0; }
        public int ResetTimer() { return 0; }
        public int PauseTimer() { return 0; }
        public int ResumeTimer() { return 0; }
    }

    public static class WindowsRecycle
    {
        // FOFX_RECYCLEONDELETE | FOFX_EARLYFAILURE | FOFX_ADDUNDORECORD |
        // FOF_NOERRORUI | FOF_SILENT | FOF_NOCONFIRMATION | FOF_WANTNUKEWARNING.
        // The cancellable PreDeleteItem check is mandatory: ALLOWUNDO alone is
        // not a recycle-only guarantee. No elevation or recursive-junction flags.
        public const uint OperationFlags = 0x00080000 | 0x00100000 | 0x20000000 | 0x0400 | 0x0004 | 0x0010 | 0x4000;
        [DllImport("shell32.dll", CharSet=CharSet.Unicode, PreserveSig=true)]
        private static extern int SHCreateItemFromParsingName(string path, IntPtr context, ref Guid iid, out IShellItem item);

        public static string Name(IShellItem item, uint kind)
        {
            if (item == null) throw new InvalidOperationException("Missing Shell item.");
            IntPtr text;
            Check(item.GetDisplayName(kind, out text), "GetDisplayName");
            try { return Marshal.PtrToStringUni(text); }
            finally { Marshal.FreeCoTaskMem(text); }
        }
        private static void Check(int hr, string operation)
        {
            if (hr < 0) throw new COMException(operation + " failed (0x" + unchecked((uint)hr).ToString("X8") + ").", hr);
        }
        public static string PreDeletePolicy(uint flags, string expected, string actual)
        {
            if ((flags & 0x80) == 0) return "Permanent deletion was refused: Shell did not mark this item for recycling.";
            if (String.IsNullOrEmpty(actual) || !String.Equals(Path.GetFullPath(expected).TrimEnd('\\'), Path.GetFullPath(actual).TrimEnd('\\'), StringComparison.OrdinalIgnoreCase))
                return "The pending delete target differs from the confirmed item.";
            return null;
        }
        public static RecycleEvidence Run(string source)
        {
            RecycleEvidence result = new RecycleEvidence();
            result.original_path = Path.GetFullPath(source);
            result.operation_flags = OperationFlags;
            result.stage = "preflight";
            IFileOperation operation = null;
            IShellItem item = null;
            RecycleSink sink = new RecycleSink(result);
            uint cookie = 0;
            bool advised = false;
            try
            {
                if (Thread.CurrentThread.GetApartmentState() != ApartmentState.STA)
                    throw new InvalidOperationException("Windows Shell recycling requires an STA process.");
                if (!File.Exists(result.original_path) && !Directory.Exists(result.original_path))
                    throw new FileNotFoundException("The selected source is unavailable.");
                Guid shellItem = new Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE");
                Check(SHCreateItemFromParsingName(result.original_path, IntPtr.Zero, ref shellItem, out item), "SHCreateItemFromParsingName");
                Type type = Type.GetTypeFromCLSID(new Guid("3AD05575-8857-4850-9277-11B85BDB8E09"), true);
                operation = (IFileOperation)Activator.CreateInstance(type);
                Check(operation.SetOperationFlags(OperationFlags), "SetOperationFlags");
                Check(operation.Advise(sink, out cookie), "Advise");
                advised = true;
                result.stage = "queued";
                result.delete_item_calls++;
                Check(operation.DeleteItem(item, null), "DeleteItem"); // Exactly one complete item, never its children.
                result.stage = "performing";
                result.operation_hresult = operation.PerformOperations();
                bool aborted;
                Check(operation.GetAnyOperationsAborted(out aborted), "GetAnyOperationsAborted");
                result.aborted = aborted;
                result.stage = "verifying";
                Check(result.operation_hresult.Value, "PerformOperations");
                if (aborted || result.error != null) throw new InvalidOperationException(result.error ?? "Windows canceled the recycle operation.");
                if (result.pre_count != 1 || result.post_count != 1 || result.delete_hresult == null || result.delete_hresult < 0 || result.finish_hresult == null || result.finish_hresult < 0)
                    throw new InvalidOperationException("Windows did not provide complete successful recycle callbacks.");
                if (String.IsNullOrEmpty(result.destination))
                    throw new InvalidOperationException("No verifiable Recycle Bin destination was returned.");
                string recycleRoot = Path.Combine(Path.GetPathRoot(result.original_path), "$Recycle.Bin") + Path.DirectorySeparatorChar;
                if (!result.destination.StartsWith(recycleRoot, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidOperationException("The returned destination is not this volume's Recycle Bin.");
                result.source_missing = !File.Exists(result.original_path) && !Directory.Exists(result.original_path);
                result.destination_exists = File.Exists(result.destination) || Directory.Exists(result.destination);
                if (!result.source_missing || !result.destination_exists)
                    throw new InvalidOperationException("The source/destination state does not confirm a completed recycle operation.");
                result.success = true;
                result.stage = "recycled";
            }
            catch (Exception error)
            {
                if (result.error == null) result.error = error.Message;
                result.success = false;
            }
            finally
            {
                if (advised) { try { operation.Unadvise(cookie); } catch { } }
                if (item != null) Marshal.ReleaseComObject(item);
                if (operation != null) Marshal.ReleaseComObject(operation);
                GC.KeepAlive(sink);
            }
            return result;
        }
    }
}
