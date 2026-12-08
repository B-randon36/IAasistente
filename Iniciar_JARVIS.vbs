Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")
RepoDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = RepoDir
WshShell.Run "node """ & RepoDir & "\scripts\desktop.mjs""", 0, False
