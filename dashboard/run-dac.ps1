# dashboard/ 内から dac コマンドを実行するラッパー。
# bruin query は cwd から Git リポジトリの root を探すため、
# --dir 指定で親ディレクトリから起動すると接続できない。
param([Parameter(ValueFromRemainingArguments)] $DacArgs)
Set-Location $PSScriptRoot
& "$env:USERPROFILE\.local\bin\dac.exe" @DacArgs
exit $LASTEXITCODE
