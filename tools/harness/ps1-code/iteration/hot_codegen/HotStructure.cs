using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

namespace HotCodegen;

/// <summary>Compares the complete declaration tree while masking only method bodies and uint field literals.</summary>
sealed class HotStructure : CSharpSyntaxRewriter {
    /// <summary>Captures the Roslyn shape of one Harness document, refusing directives that can alter conditional declarations.</summary>
    internal static SyntaxNode Capture(Document document) {
        SyntaxNode root = document.GetSyntaxRootAsync().GetAwaiter().GetResult()
            ?? throw new InvalidDataException("Missing syntax tree for " + document.Name);
        Diagnostic error = root.GetDiagnostics().FirstOrDefault(diagnostic => diagnostic.Severity == DiagnosticSeverity.Error);
        if (error != null) { throw new InvalidDataException(error.ToString()); }
        if (root.ContainsDirectives) {
            throw new InvalidDataException("Structural edit requires full conversion: directives in " + document.Name);
        }
        return new HotStructure().Visit(root);
    }

    /// <summary>Retains attributes, modifiers, return type, parameters, type constraints and declaration-only methods.</summary>
    public override SyntaxNode VisitMethodDeclaration(MethodDeclarationSyntax node) {
        if (node.Body == null && node.ExpressionBody == null) { return node; }
        return node.WithExpressionBody(null).WithSemicolonToken(default).WithBody(SyntaxFactory.Block());
    }

    /// <summary>Allows integral literals on const uint fields without masking any other initializer or changing its declaration.</summary>
    public override SyntaxNode VisitVariableDeclarator(VariableDeclaratorSyntax node) {
        if (node.Parent is VariableDeclarationSyntax declaration &&
            declaration.Parent is FieldDeclarationSyntax field &&
            field.Modifiers.Any(SyntaxKind.ConstKeyword) &&
            declaration.Type is PredefinedTypeSyntax type && type.Keyword.IsKind(SyntaxKind.UIntKeyword) &&
            node.Initializer?.Value is LiteralExpressionSyntax literal &&
            literal.IsKind(SyntaxKind.NumericLiteralExpression) && literal.Token.Value is uint or int) {
            return node.WithInitializer(node.Initializer.WithValue(
                SyntaxFactory.LiteralExpression(SyntaxKind.NumericLiteralExpression, SyntaxFactory.Literal(0u))));
        }
        return node;
    }
}
