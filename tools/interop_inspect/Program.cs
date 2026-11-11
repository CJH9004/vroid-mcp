// Inventaire des assemblages d'interop VRoid (générés par Il2CppInterop).
//
// VRoid est compilé en IL2CPP : le code est natif et les assemblages .NET générés par
// BepInEx ne contiennent que les signatures (pas de corps de méthode, donc pas de chaînes
// littérales). C'est suffisant pour répondre aux questions du type « cette API existe-t-elle
// en 2.16 ? », « quelles bibliothèques le jeu référence-t-il ? », « où est telle méthode ? ».
//
//   dotnet run -- refs  <dll...>            références d'assemblage
//   dotnet run -- find  <motif> <dll...>    types/méthodes dont le nom contient le motif
//
// Rien n'est chargé dans le processus : la lecture passe par System.Reflection.Metadata,
// donc aucune dépendance sur les DLL VRoid elles-mêmes.
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;

if (args.Length < 2)
{
    Console.Error.WriteLine("usage: InteropInspect refs <dll...> | InteropInspect find <motif> <dll...>");
    return 2;
}

var command = args[0];
var rest = args.Skip(1).ToArray();

if (command == "refs")
{
    foreach (var path in rest) DumpReferences(path);
    return 0;
}

if (command == "find")
{
    var needle = rest[0];
    foreach (var path in rest.Skip(1)) Find(path, needle);
    return 0;
}

Console.Error.WriteLine($"commande inconnue : {command}");
return 2;

static void DumpReferences(string path)
{
    using var fs = File.OpenRead(path);
    using var pe = new PEReader(fs);
    var md = pe.GetMetadataReader();
    Console.WriteLine($"=== {Path.GetFileName(path)} ===");
    foreach (var handle in md.AssemblyReferences)
    {
        var reference = md.GetAssemblyReference(handle);
        Console.WriteLine($"  {md.GetString(reference.Name)} {reference.Version}");
    }
}

static void Find(string path, string needle)
{
    using var fs = File.OpenRead(path);
    using var pe = new PEReader(fs);
    var md = pe.GetMetadataReader();
    foreach (var typeHandle in md.TypeDefinitions)
    {
        var type = md.GetTypeDefinition(typeHandle);
        var typeName = md.GetString(type.Name);
        var ns = md.GetString(type.Namespace);
        foreach (var methodHandle in type.GetMethods())
        {
            var method = md.GetMethodDefinition(methodHandle);
            var methodName = md.GetString(method.Name);
            if (methodName.Contains(needle, StringComparison.OrdinalIgnoreCase))
                Console.WriteLine($"{Path.GetFileName(path)} :: {ns}.{typeName}.{methodName}");
        }
        foreach (var propertyHandle in type.GetProperties())
        {
            var property = md.GetPropertyDefinition(propertyHandle);
            var propertyName = md.GetString(property.Name);
            if (propertyName.Contains(needle, StringComparison.OrdinalIgnoreCase))
                Console.WriteLine($"{Path.GetFileName(path)} :: {ns}.{typeName}.{propertyName} (propriété)");
        }
    }
}
