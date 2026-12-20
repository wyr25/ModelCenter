' Start ModelCenter server hidden in background (used by start_modelcenter.bat and Windows startup)
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
sh.CurrentDirectory = dir
sh.Run "cmd /c """ & dir & "\start_modelcenter.bat"" --background", 0, False
