// The compiler uses this marker for init-only record properties.
namespace System.Runtime.CompilerServices
{
    internal static class IsExternalInit { }
}

namespace ColophonWin
{
    internal static class Framework
    {
        // Do not leave timers running when a WebView or server reply arrives early.
        internal static async Task<T> WaitAsync<T>(this Task<T> reply, TimeSpan timeout,
                                                   CancellationToken cancel = default)
        {
            using var limit = CancellationTokenSource.CreateLinkedTokenSource(cancel, CancellationToken.None);
            var timer = Task.Delay(timeout, limit.Token);
            if (await Task.WhenAny(reply, timer).ConfigureAwait(false) == reply)
            {
                limit.Cancel();
                return await reply.ConfigureAwait(false);
            }
            cancel.ThrowIfCancellationRequested();
            throw new TimeoutException();
        }
    }
}
