# Pester 3.4+: the OB.099 agent task is registered from the OB.019 installer's XML: SYSTEM, no window, at boot, every
# 5 minutes as a watchdog, no time limit; the token and the agent folder are closed to other users; mysql.exe is pinned;
# BZW2.5 is not touched.
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
. (Join-Path $root 'install-ob099.ps1') -Unit 1 -Dir 'D:\fraxis-ob099' -Server 'https://erp.example'

Describe 'OB.099 agent task' {
    It 'keeps its own parameters after loading the OB.019 installer' {
        $Dir | Should Be 'D:\fraxis-ob099'
        $Server | Should Be 'https://erp.example'
        $Channel | Should Be 'signed'
        $TaskName | Should Be 'Fraxis OB099.1 agent'
    }
    $mysql = 'D:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe'
    $arguments = Get-Ob099Arguments 'D:\fraxis-ob099\ob099-agent.ps1' '1' 'https://erp.example' 'D:\fraxis-ob099' $mysql
    It 'runs the agent without a window for its press with the token, state, log and the pinned mysql.exe' {
        $arguments | Should Match '-WindowStyle Hidden'
        $arguments | Should Match '-NonInteractive'
        $arguments | Should Match '-File "D:\\fraxis-ob099\\ob099-agent\.ps1" -Unit 1 -Server https://erp\.example '
        $arguments | Should Match '-TokenPath "D:\\fraxis-ob099\\agent\.token"'
        $arguments | Should Match '-StatePath "D:\\fraxis-ob099\\state\.json"'
        $arguments | Should Match '-LogPath "D:\\fraxis-ob099\\agent\.log" -Channel signed '
        $arguments | Should Match '-MysqlExe "D:\\Program Files\\MySQL\\MySQL Server 8\.0\\bin\\mysql\.exe"$'
        $arguments -match '-Once' | Should Be $false
    }
    $xml = [xml](New-BridgeTaskXml 'powershell.exe' $arguments 'Fraxis ERP agent of OB.099.1')
    It 'is the SYSTEM boot task with a watchdog and no time limit' {
        $xml.Task.Principals.Principal.UserId | Should Be 'S-1-5-18'
        $xml.Task.Settings.ExecutionTimeLimit | Should Be 'PT0S'
        $xml.Task.Settings.MultipleInstancesPolicy | Should Be 'IgnoreNew'
        $xml.Task.Triggers.TimeTrigger.Repetition.Interval | Should Be 'PT5M'
        ($null -ne $xml.Task.Triggers.BootTrigger) | Should Be $true
        $xml.Task.Actions.Exec.Arguments | Should Be $arguments
    }
}

Describe 'server address' {
    It 'takes https; plain http only when told so' {
        { Assert-ServerUrl 'https://erp.example' $false } | Should Not Throw
        { Assert-ServerUrl 'http://erp.example' $true } | Should Not Throw
        foreach ($url in @('', 'http://erp.example', 'erp.example', 'https://')) { { Assert-ServerUrl $url $false } | Should Throw }
        { Assert-ServerUrl '' $true } | Should Throw
    }
    It 'installs the exchange script next to the agent' {
        [IO.File]::ReadAllText((Join-Path $root 'install-ob099.ps1')) | Should Match 'Copy-Item -Force \(Join-Path \$here ''erp-channel\.ps1''\)'
    }
}

Describe 'mysql.exe pinned by the installer' {
    It 'takes mysql.exe next to mysqld.exe of the MySQL service' {
        Mock Get-CimInstance { @([pscustomobject]@{ PathName = '"D:\Program Files\MySQL\MySQL Server 8.0\bin\mysqld.exe" --defaults-file="D:\ProgramData\MySQL\my.ini" MySQL80' }) }
        Mock Test-Path { $true }
        Resolve-MysqlExe '' | Should Be 'D:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe'
    }
    It 'refuses without a MySQL service or a given file' {
        Mock Get-CimInstance { @() }
        { Resolve-MysqlExe '' } | Should Throw
        Mock Test-Path { $false }
        { Resolve-MysqlExe 'E:\none\mysql.exe' } | Should Throw
    }
}

Describe 'installer source' {
    $source = Get-Content (Join-Path $root 'install-ob099.ps1') -Raw
    It 'stays ASCII' {
        [Text.Encoding]::ASCII.GetString([Text.Encoding]::ASCII.GetBytes($source)) | Should Be $source
    }
    It 'closes the token to SYSTEM (read) and Administrators, keeps an existing token without -TokenFile' {
        $source | Should Match "'\*S-1-5-18:\(R\)' '\*S-1-5-32-544:\(F\)'"
        $source | Should Match "elseif \(-not \(Test-Path \`$tokenPath\)\)"
    }
    It 'makes Administrators the owner before it removes inherited rights' {
        $owner = "/setowner '*S-1-5-32-544'"
        $source.IndexOf('$Folder ' + $owner) | Should BeGreaterThan 0
        $source.IndexOf('$Folder ' + $owner) | Should BeLessThan $source.IndexOf('$Folder /inheritance:r')
        $source.IndexOf('$Target ' + $owner) | Should BeGreaterThan 0
        $source.IndexOf('$Target ' + $owner) | Should BeLessThan $source.IndexOf('$Target /inheritance:r')
    }
    It 'never stops or blocks on BZW2.5' {
        $source -match 'Get-BusyMachineSoftware|Stop-Process|Get-Process' | Should Be $false
    }
}
