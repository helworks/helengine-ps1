$storage = $env:HELWORKS_SWEET_TEMP
if (!$storage -or ![IO.Path]::IsPathRooted($storage) -or
    [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($storage)) -ne 'C:\sweet-temp' -or
    ![IO.Directory]::Exists($storage) -or
    ([IO.File]::GetAttributes($storage) -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Set HELWORKS_SWEET_TEMP to an active directory returned by storage.request_folder.'
}

$env:TEMP=$env:TMP=$env:TMPDIR=$storage
