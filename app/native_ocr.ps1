$ErrorActionPreference='Stop'
[Console]::InputEncoding=[Text.Encoding]::UTF8
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.DataWriter,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1' })[0]
function Wait-DeskOperation([object]$Operation,[Type]$Type) {
 $task=$asTask.MakeGenericMethod($Type).Invoke($null,@($Operation))
 return $task.GetAwaiter().GetResult()
}
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if(!$engine){throw 'No installed OCR language'}
$results=[Collections.Generic.List[object]]::new()
foreach($frame in (ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd()))){
 $mem=[Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
 $writer=[Windows.Storage.Streams.DataWriter]::new($mem)
 $image=$null
 try {
  $writer.WriteBytes([Convert]::FromBase64String($frame))
  $null=Wait-DeskOperation $writer.StoreAsync() ([uint32])
  $null=$writer.DetachStream()
  $mem.Seek(0)
  $decoder=Wait-DeskOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($mem)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $image=Wait-DeskOperation $decoder.GetSoftwareBitmapAsync() ([Windows.Graphics.Imaging.SoftwareBitmap])
  $r=Wait-DeskOperation $engine.RecognizeAsync($image) ([Windows.Media.Ocr.OcrResult])
  $lines=@(foreach($line in $r.Lines){$line.Text})
  $s=[string]::Join(" / ",[string[]]$lines)
  $results.Add($s.Substring(0,[Math]::Min(650,$s.Length)))
 }finally{
   if($image){$image.Dispose()}
   $writer.Dispose()
   $mem.Dispose()
 }
}
[Console]::Write((ConvertTo-Json -InputObject $results.ToArray() -Compress))
