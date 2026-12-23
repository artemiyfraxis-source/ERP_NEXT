# Pester 3.4+: the exchange of a machine agent with ERP (erp-channel.ps1). ERP is a stub behind Invoke-ChannelPost: no
# network. An answer that ERP did not sign for this very request is no answer, so nothing reaches mbd. The same test
# vector is in backend/tests/workflows/test_machine_channel.py, where the real scripts also talk to the real server.
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('channel-' + [guid]::NewGuid())
New-Item -ItemType Directory $tmp | Out-Null
. (Join-Path $root 'ob019-writer.ps1') -LogPath (Join-Path $tmp 'commands.log') -Server 'http://erp.test'

$secret = 'erp_' + ('A' * 43)
$nextPath = '/api/production/machines/agent/writes/next'
$utf8 = New-Object System.Text.UTF8Encoding $false
$stop = '{"command":{"id":"c-1","kind":"control","action":"stop","deadline_ms":5000}}'

# ERP's part: check the request, answer $Body signed for it. $Shift - ERP's clock against this PC's.
function New-SignedAnswer([string]$Authorization, [int]$Code, [string]$Text, [long]$Shift = 0, [string]$ForNonce = '', [string]$Path = $nextPath) {
    $key = Get-ChannelKey $secret
    $nonce = $Authorization.Split('.')[2]
    if ($ForNonce) { $nonce = $ForNonce }
    $bytes = $utf8.GetBytes($Text); $time = [string]((Get-PcUnixTime) + $Shift)
    $mac = Get-ChannelMac $key @('answer', $Path, $nonce, [string]$Code, $time, (ConvertTo-Hex (Get-Sha256 $bytes)))
    return @{ code = $Code; body = $bytes; signature = ($time + '.' + $mac) }
}
function New-PlainAnswer([int]$Code, [string]$Text) { return @{ code = $Code; body = $utf8.GetBytes($Text); signature = '' } }

Describe 'signature' {
    It 'is the one ERP computes (shared vector)' {
        $nonce = '0123456789abcdef0123456789abcdef'
        $key = Get-ChannelKey $secret
        Get-ChannelAuthorization $key $nextPath $utf8.GetBytes('{"inventory":"\u041e\u0411.019"}') 1800000000L $nonce |
            Should Be 'ERP-HMAC-SHA256 5c0e15b373e46b9962905c71a9a30f96.1800000000.0123456789abcdef0123456789abcdef.a75af7a97ec2b262ea9fcb4cb8898109ea6e4b4bc0c3d23d256416e7a2516021'
        $answer = @{ code = 200; body = $utf8.GetBytes('{"command":null}'); signature = '1800000000.3805d2002253d3f22db9591d5372c74cce4a959181fbe28bc1e9c8c2bb0f3296' }
        Get-SignedTime $key $nextPath $nonce $answer | Should Be 1800000000
    }
    It 'takes a new nonce for every request' {
        (New-ChannelNonce) | Should Match '^[0-9a-f]{32}$'
        (New-ChannelNonce) | Should Not Be (New-ChannelNonce)
    }
}

Describe 'signed exchange (new agent, new server)' {
    BeforeEach { $script:ChannelClock = 0L; $script:ChannelNextWarning = [datetime]::MinValue; $script:sentAuth = @(); $script:bus = 0 }
    Mock Invoke-MbdLine { $script:bus++; '{"ok":false,"error":"no valid reply"}' }
    Mock Test-HmiOpen { $false }

    It 'never sends the token and runs a command signed for this request' {
        Mock Invoke-ChannelPost {
            $script:sentAuth += $Authorization
            if ($Url -like '*/next') { return New-SignedAnswer $Authorization 200 $stop }
            return New-SignedAnswer $Authorization 200 '{"status":"failed"}' 0 '' '/api/production/machines/agent/writes/c-1/result'
        }
        (Step-Commands $secret)['reason'] | Should Be 'mbd_error'
        $script:bus | Should BeGreaterThan 0
        $script:sentAuth.Count | Should Be 2
        ($script:sentAuth -join ' ').Contains($secret) | Should Be $false
        $script:sentAuth[0] | Should Match '^ERP-HMAC-SHA256 [0-9a-f]{32}\.\d+\.[0-9a-f]{32}\.[0-9a-f]{64}$'
    }
    $bad = @{
        'without a signature' = { New-PlainAnswer 200 $stop }
        'with a wrong signature' = { $a = New-SignedAnswer $Authorization 200 $stop; $a['signature'] = $a['signature'].Substring(0, $a['signature'].Length - 1) + 'z'; $a }
        'signed with another key' = { $a = New-SignedAnswer $Authorization 200 $stop; $a['signature'] = $a['signature'].Split('.')[0] + '.' + ('0' * 64); $a }
        'with a changed body' = { $a = New-SignedAnswer $Authorization 200 '{"command":null}'; $a['body'] = $utf8.GetBytes($stop); $a }
        'with a changed status' = { $a = New-SignedAnswer $Authorization 403 $stop; $a['code'] = 200; $a }
        'signed for another request' = { New-SignedAnswer $Authorization 200 $stop 0 ('f' * 32) }
        'signed for another path' = { New-SignedAnswer $Authorization 200 $stop 0 '' '/api/production/machines/agent/report' }
    }
    foreach ($name in $bad.Keys) {
        $make = $bad[$name]
        It ('an answer ' + $name + ' is no answer: nothing goes to mbd') {
            Mock Invoke-ChannelPost { & $make }
            (Step-Commands $secret)['http'] | Should Be 0
            $script:bus | Should Be 0
        }
    }
    It 'an answer kept from an earlier request does not run a second time' {
        $script:kept = $null
        Mock Invoke-ChannelPost { if (-not $script:kept) { $script:kept = New-SignedAnswer $Authorization 200 $stop }; $script:kept }
        [void](Step-Commands $secret)
        $script:bus | Should BeGreaterThan 0
        $script:bus = 0
        (Step-Commands $secret)['http'] | Should Be 0
        $script:bus | Should Be 0
    }
    It 'asks again once by the time of ERP when the clock of the PC is off, and keeps it' {
        $script:asked = @()
        Mock Invoke-ChannelPost {
            $at = [long]$Authorization.Split('.')[1]; $script:asked += $at
            if ([math]::Abs($at - ((Get-PcUnixTime) + 86400)) -gt 30) { return New-SignedAnswer $Authorization 401 '{"detail":"clock"}' 86400 }
            New-SignedAnswer $Authorization 200 '{"command":null}' 86400
        }
        Step-Commands $secret | Should Be $null
        $script:asked.Count | Should Be 2
        Step-Commands $secret | Should Be $null
        $script:asked.Count | Should Be 3
    }
    It 'a signed refusal that is not about the clock is asked once' {
        Mock Invoke-ChannelPost { $script:sentAuth += 'x'; New-SignedAnswer $Authorization 403 '{"detail":"no"}' }
        (Step-Commands $secret)['http'] | Should Be 403
        $script:sentAuth.Count | Should Be 1
    }
    It 'the snapshot report takes only a signed 200' {
        $path = '/api/production/machines/agent/report'
        Mock Invoke-ChannelPost { New-SignedAnswer $Authorization 200 '{"ok":true}' 0 '' $path }
        Send-Report '{}' $secret | Should Be 200
        Mock Invoke-ChannelPost { New-PlainAnswer 200 '{"ok":true}' }
        Send-Report '{}' $secret | Should Be 0
    }
}

Describe 'new agent, old server' {
    BeforeEach { $script:sentAuth = @(); $script:bus = 0; $script:ChannelNextWarning = [datetime]::MinValue }
    Mock Test-HmiOpen { $false }
    # A server before the signed exchange: knows only the token, signs nothing.
    Mock Invoke-ChannelPost {
        $script:sentAuth += $Authorization
        if ($Authorization -cne ('Bearer ' + $secret)) { return New-PlainAnswer 401 '{"detail":"login"}' }
        if ($Url -like '*/next') { return New-PlainAnswer 200 $stop }
        return New-PlainAnswer 200 '{"status":"failed"}'
    }
    Mock Invoke-MbdLine { $script:bus++; '{"ok":false,"error":"no valid reply"}' }

    It '-Channel signed: does not work, does not fall back to the token, says why once a minute' {
        Mock Write-BridgeLog { $script:logged += @($Text) }
        $script:logged = @()
        (Step-Commands $secret)['http'] | Should Be 0
        (Step-Commands $secret)['http'] | Should Be 0
        $script:bus | Should Be 0
        ($script:sentAuth -join ' ').Contains($secret) | Should Be $false
        $script:logged.Count | Should Be 1
        $script:logged[0] | Should Match 'server is older'
    }
    It '-Channel token: works as the agent before it' {
        $Channel = 'token'
        (Step-Commands $secret)['reason'] | Should Be 'mbd_error'
        $script:bus | Should BeGreaterThan 0
        $script:sentAuth.Count | Should Be 2
        $script:sentAuth[0] | Should Be ('Bearer ' + $secret)
    }
}

Describe 'source' {
    It 'stays ASCII and free of what PowerShell 2 does not have' {
        $source = [IO.File]::ReadAllText((Join-Path $root 'erp-channel.ps1'))
        [Text.Encoding]::ASCII.GetString([Text.Encoding]::ASCII.GetBytes($source)) | Should Be $source
        $source -match '\]::new\(|\[ordered\]|ConvertTo-Json\b|Invoke-RestMethod|Invoke-WebRequest|\.CopyTo\(|PSCustomObject|-in ' | Should Be $false
    }
    It 'the agents still start when run as a script (the dot-source does not hide how they were started)' {
        foreach ($name in @('ob019-bridge.ps1', 'ob099-agent.ps1')) {
            $text = [IO.File]::ReadAllText((Join-Path $root $name))
            $text.IndexOf('RunAs = $MyInvocation.InvocationName') | Should BeGreaterThan 0
            $text.IndexOf('RunAs = $MyInvocation.InvocationName') | Should BeLessThan $text.IndexOf("'erp-channel.ps1')")
            $text -match 'if \(\$MyInvocation\.InvocationName' | Should Be $false
        }
    }
}

Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
