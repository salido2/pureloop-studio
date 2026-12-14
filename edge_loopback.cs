using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

namespace PureLoopEdgeCapture
{
    static class Program
    {
        const string VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback";
        const int AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1;
        const int PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0;

        const int AUDCLNT_SHAREMODE_SHARED = 0;
        const int AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000;
        const int WAVE_FORMAT_IEEE_FLOAT = 0x0003;

        [StructLayout(LayoutKind.Sequential)]
        struct AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS
        {
            public uint TargetProcessId;
            public int ProcessLoopbackMode;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct AUDIOCLIENT_ACTIVATION_PARAMS
        {
            public int ActivationType;
            public AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS ProcessLoopbackParams;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct BLOB
        {
            public int cbSize;
            public IntPtr pBlobData;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct PROPVARIANT_BLOB
        {
            public ushort vt;
            public ushort wReserved1;
            public ushort wReserved2;
            public ushort wReserved3;
            public BLOB blobVal;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct WAVEFORMATEX
        {
            public ushort wFormatTag;
            public ushort nChannels;
            public uint nSamplesPerSec;
            public uint nAvgBytesPerSec;
            public ushort nBlockAlign;
            public ushort wBitsPerSample;
            public ushort cbSize;
        }

        [ComImport, Guid("41D949AB-9862-444A-80F6-C261334DA5EB"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IActivateAudioInterfaceCompletionHandler
        {
            void ActivateCompleted(IActivateAudioInterfaceAsyncOperation activateOperation);
        }

        [ComImport, Guid("72A22D78-CDE4-431D-B8CC-843A71199B6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IActivateAudioInterfaceAsyncOperation
        {
            void GetActivateResult(out int activateResult, [MarshalAs(UnmanagedType.IUnknown)] out object activatedInterface);
        }

        [ComImport, Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IAudioClient
        {
            int Initialize(int ShareMode, int StreamFlags, long hnsBufferDuration, long hnsPeriodicity, IntPtr pFormat, IntPtr AudioSessionGuid);
            int GetBufferSize(out uint pNumBufferFrames);
            int GetStreamLatency(out long phnsLatency);
            int GetCurrentPadding(out uint pNumPaddingFrames);
            int IsFormatSupported(int ShareMode, IntPtr pFormat, out IntPtr ppClosestMatch);
            int GetMixFormat(out IntPtr ppDeviceFormat);
            int GetDevicePeriod(out long phnsDefaultDevicePeriod, out long phnsMinimumDevicePeriod);
            int Start();
            int Stop();
            int Reset();
            int SetEventHandle(IntPtr eventHandle);
            int GetService([MarshalAs(UnmanagedType.LPStruct)] Guid riid, [MarshalAs(UnmanagedType.IUnknown)] out object ppv);
        }

        [ComImport, Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IAudioCaptureClient
        {
            int GetBuffer(out IntPtr ppData, out uint pNumFramesToRead, out uint pdwFlags, out ulong pu64DevicePosition, out ulong pu64QPCPosition);
            int ReleaseBuffer(uint NumFramesRead);
            int GetNextPacketSize(out uint pNumFramesInNextPacket);
        }

        [ComImport, Guid("94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IAgileObject { }

        class CompletionHandler : IActivateAudioInterfaceCompletionHandler, IAgileObject
        {
            public ManualResetEventSlim Done = new ManualResetEventSlim(false);
            public int Hr = -1;
            public IAudioClient AudioClient = null;

            public void ActivateCompleted(IActivateAudioInterfaceAsyncOperation activateOperation)
            {
                try
                {
                    object obj;
                    activateOperation.GetActivateResult(out Hr, out obj);
                    AudioClient = obj as IAudioClient;
                }
                catch
                {
                    Hr = -1;
                }
                finally
                {
                    Done.Set();
                }
            }
        }

        [DllImport("Mmdevapi.dll", ExactSpelling = true, PreserveSig = false)]
        static extern void ActivateAudioInterfaceAsync(
            [MarshalAs(UnmanagedType.LPWStr)] string deviceInterfacePath,
            [MarshalAs(UnmanagedType.LPStruct)] Guid riid,
            IntPtr activationParams,
            IActivateAudioInterfaceCompletionHandler completionHandler,
            out IActivateAudioInterfaceAsyncOperation activationOperation);

        static uint FindEdgeRootPid()
        {
            var procs = Process.GetProcessesByName("msedge");
            if (procs.Length == 0) return 0;
            foreach (var p in procs)
            {
                try
                {
                    if (!string.IsNullOrEmpty(p.MainWindowTitle))
                        return (uint)p.Id;
                }
                catch { }
            }
            return (uint)procs[0].Id;
        }

        static int Main(string[] args)
        {
            uint pid = 0;
            if (args.Length > 0) uint.TryParse(args[0], out pid);
            if (pid == 0) pid = FindEdgeRootPid();
            if (pid == 0)
            {
                Console.Error.WriteLine("NO_MSEDGE_PROCESS");
                return 2;
            }

            var actParams = new AUDIOCLIENT_ACTIVATION_PARAMS
            {
                ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK,
                ProcessLoopbackParams = new AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS
                {
                    TargetProcessId = pid,
                    ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE
                }
            };

            IntPtr pAct = Marshal.AllocHGlobal(Marshal.SizeOf(actParams));
            Marshal.StructureToPtr(actParams, pAct, false);

            var propVar = new PROPVARIANT_BLOB
            {
                vt = 65, // VT_BLOB
                blobVal = new BLOB
                {
                    cbSize = Marshal.SizeOf(actParams),
                    pBlobData = pAct
                }
            };
            IntPtr pProp = Marshal.AllocHGlobal(Marshal.SizeOf(propVar));
            Marshal.StructureToPtr(propVar, pProp, false);

            var handler = new CompletionHandler();
            IActivateAudioInterfaceAsyncOperation asyncOp;
            Guid iidAudioClient = new Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2");
            ActivateAudioInterfaceAsync(VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK, iidAudioClient, pProp, handler, out asyncOp);

            handler.Done.Wait(5000);
            Marshal.FreeHGlobal(pProp);
            Marshal.FreeHGlobal(pAct);

            if (handler.Hr != 0 || handler.AudioClient == null)
            {
                Console.Error.WriteLine("ACTIVATE_FAILED:" + handler.Hr);
                return 3;
            }

            var wfx = new WAVEFORMATEX
            {
                wFormatTag = WAVE_FORMAT_IEEE_FLOAT,
                nChannels = 2,
                nSamplesPerSec = 48000,
                wBitsPerSample = 32,
                nBlockAlign = 8,
                nAvgBytesPerSec = 48000 * 8,
                cbSize = 0
            };
            IntPtr pWfx = Marshal.AllocHGlobal(Marshal.SizeOf(wfx));
            Marshal.StructureToPtr(wfx, pWfx, false);

            int hrInit = handler.AudioClient.Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK, 2000000, 0, pWfx, IntPtr.Zero);
            Marshal.FreeHGlobal(pWfx);
            if (hrInit != 0)
            {
                Console.Error.WriteLine("INIT_FAILED:" + hrInit);
                return 4;
            }

            object capObj;
            Guid iidCapture = new Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317");
            handler.AudioClient.GetService(iidCapture, out capObj);
            var capture = capObj as IAudioCaptureClient;
            if (capture == null) return 5;

            handler.AudioClient.Start();
            Stream stdout = Console.OpenStandardOutput();
            byte[] zeroBuf = new byte[480 * 8]; // 10ms silence if needed

            try
            {
                while (true)
                {
                    uint packetLen = 0;
                    capture.GetNextPacketSize(out packetLen);
                    if (packetLen == 0)
                    {
                        Thread.Sleep(10);
                        continue;
                    }
                    while (packetLen > 0)
                    {
                        IntPtr dataPtr;
                        uint numFrames;
                        uint flags;
                        ulong devPos, qpcPos;
                        capture.GetBuffer(out dataPtr, out numFrames, out flags, out devPos, out qpcPos);
                        int byteCount = (int)(numFrames * 8);
                        if (byteCount > 0)
                        {
                            if ((flags & 0x2) != 0) // AUDCLNT_BUFFERFLAGS_SILENT
                            {
                                if (byteCount <= zeroBuf.Length)
                                    stdout.Write(zeroBuf, 0, byteCount);
                                else
                                    stdout.Write(new byte[byteCount], 0, byteCount);
                            }
                            else
                            {
                                byte[] buf = new byte[byteCount];
                                Marshal.Copy(dataPtr, buf, 0, byteCount);
                                stdout.Write(buf, 0, byteCount);
                            }
                        }
                        capture.ReleaseBuffer(numFrames);
                        capture.GetNextPacketSize(out packetLen);
                    }
                    stdout.Flush();
                }
            }
            catch
            {
                // Pipe closed by parent
            }
            finally
            {
                try { handler.AudioClient.Stop(); } catch { }
            }
            return 0;
        }
    }
}
