using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;

namespace Evactis.Unlocker.Core.Security;

/// <summary>
/// A password held as UTF-8 bytes in a pinned array (the GC never moves or
/// copies it) that is zeroed on Dispose. Never converted to a string.
/// </summary>
public sealed class SecretBuffer : IDisposable
{
    private readonly byte[] _bytes;
    private bool _disposed;

    private SecretBuffer(int length)
    {
        _bytes = GC.AllocateArray<byte>(length, pinned: true);
    }

    public int Length => _disposed ? throw new ObjectDisposedException(nameof(SecretBuffer)) : _bytes.Length;

    /// <summary>The secret bytes. Valid only until Dispose.</summary>
    public ReadOnlySpan<byte> Span =>
        _disposed ? throw new ObjectDisposedException(nameof(SecretBuffer)) : _bytes;

    /// <summary>Encode characters to UTF-8 (VeraCrypt's password encoding on Windows and Linux).</summary>
    public static SecretBuffer FromChars(ReadOnlySpan<char> chars, int maxBytes)
    {
        if (chars.IsEmpty)
            throw new ArgumentException("Password is empty.");
        if (chars.IndexOf('\0') >= 0)
            throw new ArgumentException("Password contains an invalid character.");
        int n;
        try
        {
            n = new UTF8Encoding(false, throwOnInvalidBytes: true).GetByteCount(chars);
        }
        catch (EncoderFallbackException)
        {
            throw new ArgumentException("Password contains an invalid character.");
        }
        if (n > maxBytes)
            throw new ArgumentException($"Password is too long (more than {maxBytes} bytes).");
        var s = new SecretBuffer(n);
        new UTF8Encoding(false, true).GetBytes(chars, s._bytes);
        return s;
    }

    public void Dispose()
    {
        if (_disposed) return;
        CryptographicOperations.ZeroMemory(_bytes);
        _disposed = true;
    }

    /// <summary>Test hook: true when every byte is zero (after Dispose).</summary>
    internal bool IsWiped() => Array.TrueForAll(_bytes, b => b == 0);
}

/// <summary>A pinned scratch buffer for driver structures, zeroed on Dispose.</summary>
public sealed class PinnedBuffer : IDisposable
{
    public byte[] Array { get; }

    public PinnedBuffer(int size)
    {
        Array = GC.AllocateArray<byte>(size, pinned: true);
    }

    public Span<byte> Span => Array;

    public void Dispose() => CryptographicOperations.ZeroMemory(Array);
}
